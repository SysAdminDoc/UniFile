# -*- mode: python ; coding: utf-8 -*-
# Run through `make build`, which gives it a fresh environment holding only requirements-windows.lock.
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

sys.path.insert(0, os.path.join(SPECPATH, 'tools'))
from build_portable_zip import project_version
from bundle_licenses import write_licenses
from smoke_pyinstaller_build import LEFTOVERS

a = Analysis(
    ['run.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('unifile/translations', 'unifile/translations'),
        ('icon.ico', '.'),
        ('icon.png', '.'),
        # Packages PyInstaller has no hook for.
        *collect_data_files('babelfish'),
        *collect_data_files('guessit'),
        *collect_data_files('puremagic'),
        *collect_data_files('reverse_geocoder'),
    ],
    hiddenimports=[
        *collect_submodules('unifile'),
        *collect_submodules('babelfish.converters'),
        *collect_submodules('isbnlib'),
        # EasyOCR can't load without it, and PyInstaller's hook only knows its old name.
        'torchvision._C_stable',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['unifile/pyinstaller_runtime.py'],
    excludes=[*LEFTOVERS, 'tkinter'],
    noarchive=False,
    optimize=0,
)
# UniFile only reads pictures with OpenCV, never video, and draws nothing with OpenGL.
a.binaries = [entry for entry in a.binaries if not any(name in entry[0] for name in ('videoio_ffmpeg', 'opengl32sw'))]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='UniFile',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    icon='icon.ico',
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='UniFile',
)
write_licenses(
    [entry[1] for toc in (a.scripts, a.pure, a.binaries, a.datas) for entry in toc],
    os.path.join(DISTPATH, 'UniFile'),
    project_version(),
)
