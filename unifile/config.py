"""UniFile — Configuration, paths, thresholds, themes, and protection."""
import atexit
import json
import os
import shutil
import stat
import sys
import time
import weakref
from datetime import datetime

from unifile.library_context import active_library_settings_path

# ── Connection registry ──────────────────────────────────────────────────────
# Long-lived SQLite connections scattered across the codebase register
# themselves here so we can close everything cleanly on interpreter exit.
# A WeakSet means nothing leaks memory if a connection is already collected.
_sqlite_registry: "weakref.WeakSet" = weakref.WeakSet()


def register_sqlite_connection(conn) -> None:
    """Register a SQLite connection for clean shutdown at interpreter exit.

    Safe to call multiple times for the same connection. Silent no-op if the
    object cannot be weakly referenced (e.g. wrapped/proxied objects).
    """
    try:
        _sqlite_registry.add(conn)
    except TypeError:
        pass


def _close_all_sqlite_connections() -> None:
    """Close every registered SQLite connection. Best-effort."""
    # Snapshot into a list because closing mutates the set.
    for conn in list(_sqlite_registry):
        try:
            conn.close()
        except Exception:
            pass


atexit.register(_close_all_sqlite_connections)


# ── Defensive JSON loaders ────────────────────────────────────────────────────
# Every settings file in _APP_DATA_DIR is JSON. If a user (or a failing write)
# corrupts one, the app should fall back to defaults instead of crashing.

def load_json_safe(path: str, default, *, expected_type: type | None = None):
    """Load `path` as JSON, returning `default` on any failure.

    Args:
        path:           filesystem path to a JSON file
        default:        value to return if the file is missing / unreadable /
                        malformed / doesn't match expected_type
        expected_type:  if set, the loaded value must be an instance of this
                        type (e.g. dict, list). Otherwise `default` is returned.

    Never raises. Callers that need to distinguish "missing" from "corrupt"
    should check `os.path.exists(path)` separately.
    """
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return default
    if expected_type is not None and not isinstance(data, expected_type):
        return default
    return data


def save_json_safe(path: str, data, *, indent: int = 2) -> bool:
    """Write `data` as JSON atomically (via tmp-then-rename). Returns True on
    success, False on any failure. Creates the parent directory as needed."""
    if not path:
        return False
    try:
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
        # os.replace is atomic on POSIX and NTFS
        os.replace(tmp, path)
        return True
    except (OSError, TypeError, ValueError):
        # Clean up tmp file if it exists
        try:
            os.remove(path + '.tmp')
        except OSError:
            pass
        return False

def _runtime_script_dir() -> str:
    """Return the directory next to the launcher, including frozen builds."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__)) if '__file__' in dir() else os.getcwd()


_SCRIPT_DIR = _runtime_script_dir()

# ── App Data Directory ────────────────────────────────────────────────────────
# Portable mode: set UNIFILE_PORTABLE=1 env var (or pass --portable to run.py)
# to store all data in ./unifile-data/ beside the script instead of %APPDATA%.
if os.environ.get('UNIFILE_PORTABLE', '').strip() == '1':
    _APP_DATA_DIR = os.path.join(_SCRIPT_DIR, 'unifile-data')
else:
    _APP_DATA_DIR = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')),
                                  'UniFile')
os.makedirs(_APP_DATA_DIR, exist_ok=True)

# One-time migration: move legacy files from script dir into _APP_DATA_DIR
_MIGRATE_FILES = [
    'corrections.json', 'classification_cache.db', 'custom_categories.json',
    'envato_api_key.txt', 'ollama_settings.json', 'undo_log.json',
    'move_log.csv', 'crash.log',
]
for _mf in _MIGRATE_FILES:
    _old = os.path.join(_SCRIPT_DIR, _mf)
    _new = os.path.join(_APP_DATA_DIR, _mf)
    if os.path.exists(_old) and not os.path.exists(_new):
        try:
            shutil.move(_old, _new)
        except Exception:
            pass
del _mf, _old, _new

# ── Confidence Thresholds ─────────────────────────────────────────────────────
CONF_HIGH   = 80   # green — high confidence
CONF_MEDIUM = 50   # yellow — medium confidence (below = red)
CONF_FUZZY_CAP = 80   # max confidence for fuzzy-match results


# ── Dark Theme ─────────────────────────────────────────────────────────────────
DARK_STYLE = ""

# ── Theme System ──────────────────────────────────────────────────────────────
# Each theme is a dict of color tokens → hex values. _build_theme_qss() renders
# them into a full QSS stylesheet. DARK_STYLE above is the "Steam Dark" default.

def _build_theme_qss(t: dict, font_size: int = 13) -> str:
    """Generate a full QSS stylesheet from a theme color token dict.

    Args:
        t:         Theme color token dict.
        font_size: Base font size in pixels (default 13). Scales the main
                   widget rule; explicit per-widget rules retain their sizes.
    """
    # Derived sizes used in the generated QSS below.
    fs_sm = max(9,  font_size - 1)   # buttons, tables, menus
    fs_xs = max(8,  font_size - 2)   # tabs, group-box, small labels
    return f"""
QMainWindow, QWidget {{
    background-color: {t['bg']}; color: {t['fg']};
    font-family: 'Segoe UI';
    font-size: {font_size}px;
    selection-background-color: {t['accent']};
    selection-color: #ffffff;
}}
QDialog {{ background-color: {t['bg']}; }}
QStatusBar {{ background: {t['header_bg']}; border-top: 1px solid {t['btn_bg']}; }}
QLabel {{ background: transparent; }}
QPushButton {{
    background-color: {t['btn_bg']}; color: {t['fg']};
    border: 1px solid {t['border']};
    min-height: 36px;
    padding: 0 16px;
    border-radius: 12px;
    font-weight: 600;
    font-size: {fs_sm}px;
    outline: none;
}}
QPushButton:hover {{ background-color: {t['btn_hover']}; color: {t['fg_bright']}; border-color: {t['border_hover']}; }}
QPushButton:pressed {{ background-color: {t['btn_pressed']}; }}
QPushButton:focus {{ border-color: {t['accent']}; }}
QPushButton:disabled {{ background-color: {t['bg_alt']}; color: {t['disabled']}; border-color: {t['btn_bg']}; }}
QPushButton:checked {{ background-color: {t['selection']}; color: {t['fg_bright']}; border-color: {t['accent']}; }}
QPushButton[class="primary"] {{
    background-color: {t['accent']}; color: {t['btn_on_accent']};
    border: 1px solid {t['accent']};
    min-height: 40px;
    padding: 0 18px;
    font-weight: 700;
    font-size: {font_size}px;
}}
QPushButton[class="primary"]:hover {{ background-color: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton[class="primary"]:pressed {{ background-color: {t['accent_pressed']}; }}
QPushButton[class="primary"]:disabled {{ background-color: {t['btn_bg']}; color: {t['disabled']}; }}
QPushButton[class="apply"] {{
    background-color: {t['green']}; color: {t['btn_on_green']};
    border: 1px solid {t['green']};
    min-height: 40px;
    padding: 0 18px;
    font-weight: 700;
    font-size: {font_size}px;
}}
QPushButton[class="apply"]:hover {{ background-color: {t['green_hover']}; border-color: {t['green_hover']}; }}
QPushButton[class="apply"]:pressed {{ background-color: {t['green_pressed']}; }}
QPushButton[class="apply"]:disabled {{ background-color: {t['btn_bg']}; color: {t['disabled']}; }}
QPushButton[class="success"] {{
    background-color: {t['green']}; color: {t['btn_on_green']};
    border: 1px solid {t['green']};
    min-height: 34px;
    padding: 0 16px;
    font-weight: 700;
}}
QPushButton[class="success"]:hover {{ background-color: {t['green_hover']}; border-color: {t['green_hover']}; }}
QPushButton[class="success"]:pressed {{ background-color: {t['green_pressed']}; }}
QPushButton[class="danger"] {{
    background-color: {t['danger_bg']}; color: {t['danger_fg']};
    border: 1px solid {t['danger_border']};
    min-height: 34px;
    padding: 0 16px;
    font-weight: 700;
}}
QPushButton[class="danger"]:hover {{ background-color: {t['danger_hover']}; }}
QPushButton[class="danger"]:pressed {{ background-color: {t['danger_pressed']}; }}
QPushButton[class="toolbar"] {{
    background-color: transparent; color: {t['muted']};
    border: 1px solid transparent;
    min-height: 30px;
    padding: 0 12px;
    font-size: 11px;
    font-weight: 600;
    border-radius: 9px;
}}
QPushButton[class="toolbar"]:hover {{ background-color: {t['bg_alt']}; color: {t['fg']}; border-color: {t['border']}; }}
QPushButton[class="toolbar"]:disabled {{ color: {t['border']}; }}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {t['input_bg']}; color: {t['fg']};
    border: 1px solid {t['border']};
    border-radius: 12px;
    padding: 8px 12px;
    font-size: {font_size}px;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {t['accent']};
}}
QLineEdit:read-only {{ color: {t['muted']}; background-color: {t['bg_alt']}; }}
QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {t['disabled']};
    background-color: {t['bg_alt']};
    border-color: {t['btn_bg']};
}}
QLineEdit, QTextEdit, QPlainTextEdit {{
    selection-background-color: {t['selection']};
}}
QLineEdit {{
    min-height: 20px;
    placeholder-text-color: {t['muted']};
}}
QComboBox {{
    padding: 7px 12px;
    min-height: 30px;
}}
QComboBox:hover {{ border-color: {t['border_hover']}; }}
QComboBox::drop-down {{ border: none; width: 30px; }}
QComboBox::down-arrow {{
    image: none; border-left: 5px solid transparent;
    border-right: 5px solid transparent; border-top: 5px solid {t['muted']}; margin-right: 10px;
}}
QComboBox QAbstractItemView {{
    background-color: {t['input_bg']}; color: {t['fg']}; border: 1px solid {t['border']};
    selection-background-color: {t['selection']}; selection-color: #ffffff;
    outline: none; padding: 6px; border-radius: 10px;
}}
QSpinBox {{
    padding: 6px 10px;
    font-size: 12px;
}}
QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t['border_hover']}; }}
QTableView, QTreeWidget, QListWidget {{
    background-color: {t['input_bg']}; alternate-background-color: {t['bg_alt']};
    color: {t['fg']}; border: 1px solid {t['border']}; border-radius: 12px;
    gridline-color: transparent; font-size: {fs_sm}px; outline: none;
    selection-background-color: {t['selection']}; selection-color: {t['fg_bright']};
}}
QTableWidget::item, QTreeWidget::item, QListWidget::item {{
    padding: 7px 10px;
}}
QTableWidget::item {{
    border-bottom: 1px solid {t['btn_bg']};
}}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: {t['selection']};
}}
QTableWidget::item:hover, QTreeWidget::item:hover, QListWidget::item:hover {{
    background-color: {t['row_hover']};
}}
QHeaderView::section {{
    background-color: {t['header_bg']}; color: {t['muted']};
    font-weight: 700; font-size: 11px; letter-spacing: 0.2px;
    padding: 10px 12px; border: none;
    border-bottom: 1px solid {t['btn_bg']}; border-right: 1px solid {t['btn_bg']};
}}
QHeaderView::section:hover {{ color: {t['fg']}; }}
QHeaderView::section:first {{ padding-left: 16px; }}
QTableCornerButton::section {{
    background-color: {t['header_bg']};
    border: none;
    border-bottom: 1px solid {t['btn_bg']};
    border-right: 1px solid {t['btn_bg']};
}}
QAbstractScrollArea {{
    background: transparent;
    border: none;
}}
QFrame[class="card"], QWidget[class="card"] {{
    background: {t['bg_alt']};
    border: 1px solid {t['border']};
    border-radius: 16px;
}}
QTabWidget::pane {{
    border: 1px solid {t['border']};
    border-radius: 14px;
    background: {t['bg_alt']};
    top: -1px;
}}
QTabBar::tab {{
    background: {t['header_bg']};
    color: {t['muted']};
    padding: 9px 16px;
    border: 1px solid transparent;
    border-radius: 12px;
    margin-right: 6px;
    font-size: {fs_xs}px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    background: {t['selection']};
    color: {t['fg_bright']};
    border-color: {t['border']};
}}
QTabBar::tab:hover {{
    color: {t['fg']};
}}
QScrollBar:vertical {{ background: transparent; width: 12px; border: none; margin: 6px 0; }}
QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 6px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {t['border_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; border: none; margin: 0 6px; }}
QScrollBar::handle:horizontal {{ background: {t['border']}; border-radius: 6px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {t['border_hover']}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QCheckBox {{ background: transparent; spacing: 8px; color: {t['fg']}; min-height: {font_size + 9}px; }}
QCheckBox::indicator {{
    width: 18px; height: 18px; border-radius: 6px;
    border: 2px solid {t['border']}; background: {t['input_bg']};
}}
QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
QCheckBox::indicator:unchecked:hover {{ border-color: {t['border_hover']}; }}
QCheckBox:disabled {{ color: {t['disabled']}; }}
QCheckBox::indicator:disabled {{ background: {t['bg_alt']}; border-color: {t['btn_bg']}; }}
QSlider::groove:horizontal {{ background: {t['btn_bg']}; height: 6px; border-radius: 999px; }}
QSlider::sub-page:horizontal {{ background: {t['selection']}; border-radius: 999px; }}
QSlider::handle:horizontal {{
    background: {t['accent']};
    width: 16px; height: 16px; margin: -5px 0;
    border-radius: 8px; border: 2px solid {t['header_bg']};
}}
QSlider::handle:horizontal:hover {{ background: {t['accent_hover']}; }}
QMenuBar {{
    background-color: {t['header_bg']};
    color: {t['muted']};
    border-bottom: 1px solid {t['btn_bg']};
    padding: 4px 6px;
    font-size: {fs_sm}px;
}}
QMenuBar::item {{ padding: 6px 12px; border-radius: 8px; }}
QMenuBar::item:selected {{ background-color: {t['bg_alt']}; color: {t['fg']}; }}
QMenu {{
    background-color: {t['input_bg']}; color: {t['fg']};
    border: 1px solid {t['border']}; border-radius: 10px; padding: 6px;
}}
QMenu::item {{ padding: 8px 24px 8px 16px; border-radius: 8px; }}
QMenu::item:selected {{ background-color: {t['selection']}; }}
QMenu::separator {{ height: 1px; background: {t['btn_bg']}; margin: 4px 8px; }}
QGroupBox {{
    background-color: {t['bg_alt']};
    border: 1px solid {t['border']};
    border-radius: 12px;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
    font-weight: 700;
    font-size: 11px;
    color: {t['muted']};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 8px; color: {t['muted']}; }}
QToolTip {{
    background-color: {t['header_bg']};
    color: {t['fg']};
    border: 1px solid {t['border']};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
}}
QProgressBar {{
    background-color: {t['bg_alt']};
    border: 1px solid {t['border']};
    border-radius: 999px;
    min-height: 10px;
    text-align: center;
    padding: 1px;
}}
QProgressBar::chunk {{ background-color: {t['accent']}; border-radius: 999px; }}
QSplitter::handle {{
    background: {t['btn_bg']};
}}
QSplitter::handle:hover {{
    background: {t['border_hover']};
}}
"""

# ── Theme Palettes ───────────────────────────────────────────────────────────
THEME_STEAM_DARK = {
    'name': 'Steam Dark', 'sidebar_bg': '#080e16', 'sidebar_brand': '#060b12',
    'sidebar_border': '#1b2838', 'sidebar_section': '#3a4f65',
    'sidebar_btn': '#7a8a9a', 'sidebar_btn_hover_bg': '#0d1926',
    'sidebar_btn_hover_border': '#1e3a5c', 'sidebar_btn_active_bg': '#0f1f30',
    'sidebar_btn_active_fg': '#4fc3f7', 'sidebar_btn_active_border': '#1a6bc4',
    'sidebar_profile_bg': '#0d1520', 'sidebar_profile_fg': '#a78bfa',
    'sidebar_profile_border': '#1e3050',
    'bg': '#0f1923', 'bg_alt': '#121e2b', 'fg': '#c5cdd8', 'fg_bright': '#e0e6ec',
    'btn_bg': '#1b2838', 'btn_fg': '#8f98a0', 'btn_hover': '#1e3a5f',
    'btn_pressed': '#254a73', 'border': '#2a3f5f', 'border_hover': '#3d6a9e',
    'input_bg': '#141d26', 'header_bg': '#0a1219',
    'accent': '#1a6bc4', 'accent_hover': '#2080e0', 'accent_pressed': '#1560b0',
    'green': '#1b8553', 'green_hover': '#22a366', 'green_pressed': '#167045',
    'btn_on_accent': '#ffffff', 'btn_on_green': '#ffffff',
    'selection': '#1a3a5c', 'row_hover': '#152535',
    'muted': '#6b7785', 'disabled': '#3a4654',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

THEME_CATPPUCCIN_MOCHA = {
    'name': 'Catppuccin Mocha', 'sidebar_bg': '#11111b', 'sidebar_brand': '#0e0e18',
    'sidebar_border': '#313244', 'sidebar_section': '#585b70',
    'sidebar_btn': '#a6adc8', 'sidebar_btn_hover_bg': '#181825',
    'sidebar_btn_hover_border': '#45475a', 'sidebar_btn_active_bg': '#1e1e2e',
    'sidebar_btn_active_fg': '#89b4fa', 'sidebar_btn_active_border': '#89b4fa',
    'sidebar_profile_bg': '#181825', 'sidebar_profile_fg': '#cba6f7',
    'sidebar_profile_border': '#45475a',
    'bg': '#1e1e2e', 'bg_alt': '#181825', 'fg': '#cdd6f4', 'fg_bright': '#e4e8f4',
    'btn_bg': '#313244', 'btn_fg': '#a6adc8', 'btn_hover': '#45475a',
    'btn_pressed': '#585b70', 'border': '#45475a', 'border_hover': '#585b70',
    'input_bg': '#181825', 'header_bg': '#11111b',
    'accent': '#89b4fa', 'accent_hover': '#a6c8ff', 'accent_pressed': '#6d9de8',
    'green': '#a6e3a1', 'green_hover': '#b8f0b4', 'green_pressed': '#8ad085',
    'btn_on_accent': '#1e1e2e', 'btn_on_green': '#1e1e2e',
    'selection': '#313244', 'row_hover': '#252536',
    'muted': '#6c7086', 'disabled': '#45475a',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

THEME_OLED_BLACK = {
    'name': 'OLED Black', 'sidebar_bg': '#000000', 'sidebar_brand': '#000000',
    'sidebar_border': '#1a1a1a', 'sidebar_section': '#444444',
    'sidebar_btn': '#888888', 'sidebar_btn_hover_bg': '#0a0a0a',
    'sidebar_btn_hover_border': '#333333', 'sidebar_btn_active_bg': '#111111',
    'sidebar_btn_active_fg': '#00d4ff', 'sidebar_btn_active_border': '#0099cc',
    'sidebar_profile_bg': '#080808', 'sidebar_profile_fg': '#b388ff',
    'sidebar_profile_border': '#222222',
    'bg': '#000000', 'bg_alt': '#0a0a0a', 'fg': '#d0d0d0', 'fg_bright': '#f0f0f0',
    'btn_bg': '#1a1a1a', 'btn_fg': '#909090', 'btn_hover': '#252525',
    'btn_pressed': '#333333', 'border': '#2a2a2a', 'border_hover': '#444444',
    'input_bg': '#0d0d0d', 'header_bg': '#000000',
    'accent': '#0099cc', 'accent_hover': '#00bbee', 'accent_pressed': '#007799',
    'green': '#00aa55', 'green_hover': '#00cc66', 'green_pressed': '#008844',
    'btn_on_accent': '#ffffff', 'btn_on_green': '#ffffff',
    'selection': '#1a1a2e', 'row_hover': '#111118',
    'muted': '#666666', 'disabled': '#333333',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

THEME_GITHUB_DARK = {
    'name': 'GitHub Dark', 'sidebar_bg': '#0d1117', 'sidebar_brand': '#090c10',
    'sidebar_border': '#21262d', 'sidebar_section': '#484f58',
    'sidebar_btn': '#8b949e', 'sidebar_btn_hover_bg': '#161b22',
    'sidebar_btn_hover_border': '#30363d', 'sidebar_btn_active_bg': '#1a2030',
    'sidebar_btn_active_fg': '#58a6ff', 'sidebar_btn_active_border': '#1f6feb',
    'sidebar_profile_bg': '#0d1117', 'sidebar_profile_fg': '#d2a8ff',
    'sidebar_profile_border': '#30363d',
    'bg': '#0d1117', 'bg_alt': '#161b22', 'fg': '#c9d1d9', 'fg_bright': '#e6edf3',
    'btn_bg': '#21262d', 'btn_fg': '#8b949e', 'btn_hover': '#30363d',
    'btn_pressed': '#3d444d', 'border': '#30363d', 'border_hover': '#484f58',
    'input_bg': '#0d1117', 'header_bg': '#010409',
    'accent': '#1f6feb', 'accent_hover': '#388bfd', 'accent_pressed': '#1a5cc8',
    'green': '#238636', 'green_hover': '#2ea043', 'green_pressed': '#1a7f37',
    'btn_on_accent': '#ffffff', 'btn_on_green': '#ffffff',
    'selection': '#1a2332', 'row_hover': '#131920',
    'muted': '#484f58', 'disabled': '#30363d',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

THEME_NORD = {
    'name': 'Nord', 'sidebar_bg': '#242933', 'sidebar_brand': '#1e222b',
    'sidebar_border': '#3b4252', 'sidebar_section': '#616e88',
    'sidebar_btn': '#b0bec5', 'sidebar_btn_hover_bg': '#2e3440',
    'sidebar_btn_hover_border': '#434c5e', 'sidebar_btn_active_bg': '#3b4252',
    'sidebar_btn_active_fg': '#88c0d0', 'sidebar_btn_active_border': '#5e81ac',
    'sidebar_profile_bg': '#2e3440', 'sidebar_profile_fg': '#b48ead',
    'sidebar_profile_border': '#434c5e',
    'bg': '#2e3440', 'bg_alt': '#3b4252', 'fg': '#d8dee9', 'fg_bright': '#eceff4',
    'btn_bg': '#3b4252', 'btn_fg': '#b0bec5', 'btn_hover': '#434c5e',
    'btn_pressed': '#4c566a', 'border': '#434c5e', 'border_hover': '#4c566a',
    'input_bg': '#2e3440', 'header_bg': '#242933',
    'accent': '#5e81ac', 'accent_hover': '#81a1c1', 'accent_pressed': '#4c6d96',
    'green': '#a3be8c', 'green_hover': '#b4d09c', 'green_pressed': '#8aab73',
    'btn_on_accent': '#ffffff', 'btn_on_green': '#2e3440',
    'selection': '#3b4252', 'row_hover': '#353c4a',
    'muted': '#616e88', 'disabled': '#4c566a',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

THEME_DRACULA = {
    'name': 'Dracula', 'sidebar_bg': '#1e1f29', 'sidebar_brand': '#191a23',
    'sidebar_border': '#44475a', 'sidebar_section': '#6272a4',
    'sidebar_btn': '#b0b8d1', 'sidebar_btn_hover_bg': '#282a36',
    'sidebar_btn_hover_border': '#44475a', 'sidebar_btn_active_bg': '#2c2e3e',
    'sidebar_btn_active_fg': '#bd93f9', 'sidebar_btn_active_border': '#bd93f9',
    'sidebar_profile_bg': '#282a36', 'sidebar_profile_fg': '#ff79c6',
    'sidebar_profile_border': '#44475a',
    'bg': '#282a36', 'bg_alt': '#2c2e3e', 'fg': '#f8f8f2', 'fg_bright': '#ffffff',
    'btn_bg': '#44475a', 'btn_fg': '#b0b8d1', 'btn_hover': '#515470',
    'btn_pressed': '#5e6180', 'border': '#44475a', 'border_hover': '#6272a4',
    'input_bg': '#21222c', 'header_bg': '#191a23',
    'accent': '#bd93f9', 'accent_hover': '#d0aaff', 'accent_pressed': '#a77de0',
    'green': '#50fa7b', 'green_hover': '#70ff95', 'green_pressed': '#38d960',
    'btn_on_accent': '#1a1a2e', 'btn_on_green': '#1a1a2e',
    'selection': '#383a4c', 'row_hover': '#30323f',
    'muted': '#6272a4', 'disabled': '#44475a',
    'danger_bg': '#3a1f25', 'danger_fg': '#ffb4c0', 'danger_border': '#6e3241',
    'danger_hover': '#4a2730', 'danger_pressed': '#341b21',
}

# High Contrast (WCAG AA — all foreground/background pairs exceed 4.5:1)
THEME_HIGH_CONTRAST = {
    'name': 'High Contrast',
    'sidebar_bg': '#000000', 'sidebar_brand': '#000000',
    'sidebar_border': '#ffffff', 'sidebar_section': '#ffff00',
    'sidebar_btn': '#ffffff', 'sidebar_btn_hover_bg': '#1a1a1a',
    'sidebar_btn_hover_border': '#ffff00', 'sidebar_btn_active_bg': '#002800',
    'sidebar_btn_active_fg': '#00ff00', 'sidebar_btn_active_border': '#00ff00',
    'sidebar_profile_bg': '#111111', 'sidebar_profile_fg': '#ffff00',
    'sidebar_profile_border': '#ffffff',
    'bg': '#000000', 'bg_alt': '#111111', 'fg': '#ffffff', 'fg_bright': '#ffffff',
    'btn_bg': '#222222', 'btn_fg': '#ffffff', 'btn_hover': '#333333',
    'btn_pressed': '#444444', 'border': '#ffffff', 'border_hover': '#ffff00',
    'input_bg': '#111111', 'header_bg': '#0a0a0a',
    'accent': '#ffff00', 'accent_hover': '#ffff55', 'accent_pressed': '#cccc00',
    'green': '#00ff00', 'green_hover': '#44ff44', 'green_pressed': '#00cc00',
    'btn_on_accent': '#000000', 'btn_on_green': '#000000',
    'selection': '#003300', 'row_hover': '#1a1a1a',
    'muted': '#cccccc', 'disabled': '#888888',
    'danger_bg': '#440000', 'danger_fg': '#ff4444', 'danger_border': '#ff0000',
    'danger_hover': '#660000', 'danger_pressed': '#330000',
}

# Registry: name → palette dict
THEMES = {
    'Steam Dark':        THEME_STEAM_DARK,
    'Catppuccin Mocha':  THEME_CATPPUCCIN_MOCHA,
    'OLED Black':        THEME_OLED_BLACK,
    'GitHub Dark':       THEME_GITHUB_DARK,
    'Nord':              THEME_NORD,
    'Dracula':           THEME_DRACULA,
    'High Contrast':     THEME_HIGH_CONTRAST,
}

DARK_STYLE = _build_theme_qss(THEME_STEAM_DARK)

_THEME_SETTINGS_FILE = os.path.join(_APP_DATA_DIR, 'theme.json')
_cached_theme_name: str | None = None
_cached_theme_names: dict[str, str] = {}


def _theme_settings_path() -> str:
    return active_library_settings_path('theme.json') or _THEME_SETTINGS_FILE

def load_theme_name() -> str:
    global _cached_theme_name
    path = _theme_settings_path()
    if path in _cached_theme_names:
        return _cached_theme_names[path]
    name = None
    candidates = [path]
    if path != _THEME_SETTINGS_FILE:
        candidates.append(_THEME_SETTINGS_FILE)
    for candidate in candidates:
        try:
            with open(candidate, encoding='utf-8') as f:
                name = json.load(f).get('theme', 'Steam Dark')
            break
        except (OSError, ValueError):
            continue
    if name is None:
        name = 'Steam Dark'
    _cached_theme_names[path] = name
    _cached_theme_name = name
    return name

def save_theme_name(name: str):
    global _cached_theme_name
    path = _theme_settings_path()
    _cached_theme_name = name
    _cached_theme_names[path] = name
    save_json_safe(path, {'theme': name})

def get_active_theme() -> dict:
    return THEMES.get(load_theme_name(), THEME_STEAM_DARK)

def get_active_stylesheet() -> str:
    name = load_theme_name()
    fs = load_font_size()
    if name == 'Steam Dark' and fs == 13:
        return DARK_STYLE
    theme = THEMES.get(name, THEME_STEAM_DARK)
    return _build_theme_qss(theme, fs)

# ── Font Size ─────────────────────────────────────────────────────────────────

_FONT_SIZE_FILE = os.path.join(_APP_DATA_DIR, 'accessibility.json')
_DEFAULT_FONT_SIZE = 13
_cached_font_size: int | None = None

def load_font_size() -> int:
    """Return the saved UI font size (pixels, default 13)."""
    global _cached_font_size
    if _cached_font_size is not None:
        return _cached_font_size
    try:
        with open(_FONT_SIZE_FILE, encoding='utf-8') as f:
            val = json.load(f).get('font_size', _DEFAULT_FONT_SIZE)
        _cached_font_size = max(8, min(20, int(val)))
    except (OSError, ValueError):
        _cached_font_size = _DEFAULT_FONT_SIZE
    return _cached_font_size

def save_font_size(size: int) -> None:
    """Persist font size and invalidate the cache."""
    global _cached_font_size
    size = max(8, min(20, int(size)))
    _cached_font_size = size
    save_json_safe(_FONT_SIZE_FILE, {'font_size': size})

# ── Protected Paths ──────────────────────────────────────────────────────────
# System folders and important files that should NEVER be moved/deleted/renamed.

_PROTECTED_PATHS_FILE = os.path.join(_APP_DATA_DIR, 'protected_paths.json')
_cached_protected_paths: dict | None = None
_protection_cache: tuple = (None, set(), set(), 0.0)  # the list, its names and places, until when they're trusted
_real_folder: tuple = ("", "", 0.0)  # the last folder asked about, where it really is, until when that's trusted

def _default_protected_paths() -> list:
    """Platform-aware default protected system paths."""
    paths = []
    if sys.platform == 'win32':
        win = os.environ.get('SystemRoot', r'C:\Windows')
        paths += [
            win,
            os.path.join(os.environ.get('SystemDrive', 'C:'), os.sep, 'Program Files'),
            os.path.join(os.environ.get('SystemDrive', 'C:'), os.sep, 'Program Files (x86)'),
            os.path.join(os.environ.get('SystemDrive', 'C:'), os.sep, 'ProgramData'),
            os.path.join(os.environ.get('USERPROFILE', ''), 'AppData'),
            os.path.join(os.environ.get('USERPROFILE', ''), 'NTUSER.DAT'),
            os.environ.get('SystemRoot', r'C:\Windows') + r'\System32',
            os.environ.get('SystemRoot', r'C:\Windows') + r'\SysWOW64',
            '$RECYCLE.BIN', 'System Volume Information', 'Recovery',
            'pagefile.sys', 'hiberfil.sys', 'swapfile.sys',
            'desktop.ini', 'thumbs.db', 'ntldr', 'bootmgr',
        ]
    else:
        paths += [
            '/bin', '/sbin', '/usr', '/lib', '/lib64', '/boot', '/dev',
            '/proc', '/sys', '/etc', '/var/run', '/var/lock',
        ]
    # Universal
    paths += [
        '.git', '.svn', '.hg', '__pycache__', 'node_modules',
        '.env', '.ssh', '.gnupg', '.aws', '.kube',
    ]
    return paths

def load_protected_paths() -> dict:
    """Returns {'system': [...], 'custom': [...], 'enabled': bool, 'allowed_projects': [...], 'damaged': bool}.

    With a damaged list nobody knows what the user protected, so everything is, until there's a new one.
    """
    global _cached_protected_paths
    if _cached_protected_paths is not None and not _cached_protected_paths.get('damaged'):
        return _cached_protected_paths
    saved, damaged = {}, False
    try:
        with open(_PROTECTED_PATHS_FILE, encoding='utf-8') as f:
            saved = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        damaged = True
    if damaged or not _is_protected_list(saved):
        saved, damaged = {}, True
    _cached_protected_paths = {
        'system': _default_protected_paths(),
        'custom': saved.get('custom', []),
        'enabled': saved.get('enabled', True),
        'allowed_projects': saved.get('allowed_projects', []),
        'damaged': damaged,
    }
    return _cached_protected_paths

def _is_protected_list(saved) -> bool:
    return isinstance(saved, dict) and isinstance(saved.get('enabled', True), bool) and all(
        isinstance(saved.get(key, []), list) and all(isinstance(entry, str) for entry in saved.get(key, []))
        for key in ('custom', 'allowed_projects'))

def protection_is_damaged() -> bool:
    return bool(load_protected_paths().get('damaged'))

def load_allowed_projects() -> list[str]:
    """Return the project and app folders the user lets UniFile work inside."""
    return list(load_protected_paths().get('allowed_projects', []))

def save_protected_paths(custom: list, enabled: bool = True, allowed_projects: list | None = None) -> bool:
    """Save the user's list. The allowed projects stay as they are unless given. A damaged list is kept as .bad."""
    global _cached_protected_paths
    if allowed_projects is None:
        allowed_projects = load_allowed_projects()
    if protection_is_damaged():
        try:
            shutil.copy2(_PROTECTED_PATHS_FILE, _PROTECTED_PATHS_FILE + '.bad')
        except OSError:
            pass
    saved = {'custom': custom, 'enabled': enabled, 'allowed_projects': allowed_projects}
    _cached_protected_paths = {'system': _default_protected_paths(), **saved}
    return save_json_safe(_PROTECTED_PATHS_FILE, saved)

def _protection_rules(prot: dict) -> tuple[set, set]:
    """Return the protected names and the protected full paths, normalized."""
    global _protection_cache
    # A drive letter or a link on the list can lead somewhere else by now.
    if _protection_cache[0] is not prot or time.monotonic() > _protection_cache[3]:
        began = time.monotonic()
        names, paths = set(), set()
        for entry in prot['system'] + prot['custom']:
            try:
                if entry and _is_place(entry):
                    paths.add(os.path.normcase(os.path.normpath(entry)))
                    if not entry.startswith(('\\\\', '//')):  # a server that's off would hold this up for seconds
                        paths.add(os.path.normcase(real_path(entry)))
                elif entry:
                    names.add(os.path.normcase(entry))
            except (ValueError, TypeError):
                continue
        now = time.monotonic()
        # A mapped drive whose server is off takes seconds to say so. That mustn't happen all the time.
        _protection_cache = (prot, names, paths, now + max(3, 100 * (now - began)))
    return _protection_cache[1], _protection_cache[2]

def _is_place(entry: str) -> bool:
    """Tell a full path on the protected list from a name that's protected wherever it is."""
    return os.sep in entry or '/' in entry or '\\' in entry

def own_protected_names() -> set[str]:
    """The names the user protected, without the built-in ones that nearly every project folder holds."""
    prot = load_protected_paths()
    if not prot['enabled']:
        return set()
    return {os.path.normcase(entry) for entry in prot['custom'] if entry and not _is_place(entry)}

def real_path(path: str) -> str:
    """Where *path* is without links, mapped or SUBST drives and long-path prefixes on the way."""
    real = os.path.realpath(path)
    if real.startswith('\\\\?\\UNC\\'):
        return '\\\\' + real[8:]
    return real[4:] if real.startswith('\\\\?\\') else real

def _long_name(path: str) -> str:
    """The name Windows shows for something that's asked for by its short one. Empty when there's nothing."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    ctypes.windll.kernel32.GetLongPathNameW(os.path.abspath(path), buffer, len(buffer))
    return os.path.basename(buffer.value)

def _real_place(path: str) -> str:
    """Like real_path, but a link stays the link. A scan asks for every file, so the last folder is kept."""
    global _real_folder
    folder, name = os.path.split(path)
    if os.name == 'nt' and ('~' in name or name.endswith(('.', ' '))):  # "TAXPAP~1" and "taxes." are other spellings
        name = _long_name(path) or name
    asked, real, until = _real_folder
    if asked != folder or time.monotonic() > until:
        real = real_path(folder)
        _real_folder = (folder, real, time.monotonic() + 1)
    return os.path.normcase(os.path.join(real, name))

def is_protected_itself(path: str) -> bool:
    """Like is_protected, but not for something that is only inside a protected folder."""
    prot = load_protected_paths()
    if not path or not prot['enabled']:
        return False
    if prot.get('damaged'):
        return True
    norm = os.path.normcase(os.path.normpath(path))
    names, paths = _protection_rules(prot)
    return norm in paths or os.path.basename(norm) in names or _real_place(norm) in paths

def _is_drive(path: str) -> bool:
    """Like os.path.ismount, which takes milliseconds on Windows and is asked for every file of a scan."""
    if os.name != 'nt':
        return os.path.ismount(path)
    if os.path.splitdrive(path)[1] in ('', os.sep):
        return True
    try:
        mounted = os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    except (OSError, ValueError):
        return False
    return bool(mounted) and os.path.ismount(path)

def holds_protected(path: str) -> bool:
    """Whether a path on the protected list is somewhere inside this folder."""
    prot = load_protected_paths()
    if not path or not prot['enabled']:
        return False
    if prot.get('damaged'):
        return True
    inside = tuple(os.path.normcase(place) + os.sep for place in (os.path.normpath(path), real_path(path)))
    return any(entry.startswith(inside) for entry in _protection_rules(prot)[1])

def is_protected(path: str) -> bool:
    """Check if a path (file or folder) is protected from operations.
    Matches by exact path, basename, or if the path is inside a protected directory,
    also when it's named through a link or a mapped drive.
    Filesystem roots (C:\\, D:\\, /) are always protected."""
    if not path:
        return False
    prot = load_protected_paths()
    if not prot['enabled']:
        return False
    if prot.get('damaged'):
        return True
    try:
        norm = os.path.normcase(os.path.normpath(path))
    except (ValueError, TypeError):
        return False
    if _is_drive(norm):
        return True
    names, paths = _protection_rules(prot)
    places = {norm, _real_place(norm)}
    # Any segment counts, so ".git/config" is protected by the entry ".git".
    if any(not names.isdisjoint(place.replace('\\', '/').split('/')) for place in places):
        return True
    return any(place in paths or any(place.startswith(entry + os.sep) for entry in paths) for place in places)


# ── File path constants ────────────────────────────────────────────────────────
# ── Undo / operation log ──────────────────────────────────────────────────────
_UNDO_LOG_FILE = os.path.join(_APP_DATA_DIR, 'undo_log.json')
_UNDO_STACK_FILE = os.path.join(_APP_DATA_DIR, 'undo_stack.json')
_CSV_LOG_FILE = os.path.join(_APP_DATA_DIR, 'move_log.csv')
_LAST_CONFIG_FILE = os.path.join(_APP_DATA_DIR, 'last_scan_config.json')
_WATCH_HISTORY_FILE = os.path.join(_APP_DATA_DIR, 'watch_history.json')
_WATCH_HISTORY_MAX = 500

def append_watch_event(event: dict):
    """Append an event to the watch history log. Each event is a dict with
    keys like: timestamp, folder, action, files, details."""
    event.setdefault('timestamp', datetime.now().isoformat())
    try:
        history = load_watch_history()
    except Exception:
        history = []
    history.append(event)
    if len(history) > _WATCH_HISTORY_MAX:
        history = history[-_WATCH_HISTORY_MAX:]
    try:
        with open(_WATCH_HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(history, f, indent=1)
    except OSError:
        pass

def load_watch_history() -> list:
    try:
        with open(_WATCH_HISTORY_FILE, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []

def clear_watch_history():
    try:
        os.remove(_WATCH_HISTORY_FILE)
    except OSError:
        pass
_PROFILES_DIR = os.path.join(_APP_DATA_DIR, 'profiles')
os.makedirs(_PROFILES_DIR, exist_ok=True)

# ── Category Presets ─────────────────────────────────────────────────────────
_PRESETS_DIR = os.path.join(_APP_DATA_DIR, 'category_presets')
os.makedirs(_PRESETS_DIR, exist_ok=True)

_CUSTOM_CATS_FILE = os.path.join(_APP_DATA_DIR, 'custom_categories.json')
_FACE_DB_FILE = os.path.join(_APP_DATA_DIR, 'face_db.json')

_PC_SCAN_CACHE_DB = os.path.join(_APP_DATA_DIR, 'scan_cache.db')
_CSV_RULES_FILE = os.path.join(_APP_DATA_DIR, 'sort_rules.csv')
