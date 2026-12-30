# -*- mode: python -*-
"""PyInstaller spec for PDS — one-folder, windowed.

Build with:
    pyinstaller packaging/pds.spec
"""

from pathlib import Path as _P
from PyInstaller.utils.hooks import collect_data_files

_PROJ_ROOT = _P.cwd()


block_cipher = None

a = Analysis(
    [str(_PROJ_ROOT / 'main.py')],
    pathex=[str(_PROJ_ROOT)],
    binaries=[],
    datas=collect_data_files('pypdfium2'),
    hiddenimports=[
        'pikepdf',
        'pypdfium2',
        'PIL',
        'PIL.Image',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'numpy', 'scipy', 'pandas'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PDS',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # windowed
    disable_windowed_traceback=False,
    icon=None,              # drop 'pds.ico' here later
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PDS',
)
