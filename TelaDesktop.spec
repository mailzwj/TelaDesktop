# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Tela Desktop (onedir, windowed).

Run through ``build.ps1``; it passes ``--distpath dist`` and the spec computes
the repo root from ``SPECPATH`` so it works from any working directory.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve()
DIST = ROOT / "web" / "dist"
VERSION_FILE = ROOT / "build" / "version_info.txt"

if not (DIST / "index.html").is_file():
    raise SystemExit("web/dist/index.html is missing - run `pnpm build` in web/ first")

webview_datas, webview_binaries, webview_hidden = collect_all("webview")

datas = [
    (str(DIST), "web/dist"),
    # Model download manifest, read by app/paths.models_manifest_path().
    (str(ROOT / "resources" / "models" / "manifest.json"), "resources/models"),
    # H3 prompt-writing skill, read by app/prompt_h3.load_skill().
    (str(ROOT / "resources" / "skills"), "resources/skills"),
    # Video tutorials manifest + Douyin QR images, read by app/tutorials.py.
    (str(ROOT / "resources" / "tutorials"), "resources/tutorials"),
    *webview_datas,
]

hiddenimports = [
    *webview_hidden,
    # httpx imports socksio lazily inside a function, so PyInstaller's static
    # analysis cannot see it; without it a SOCKS proxy download raises ImportError.
    *collect_submodules("socksio"),
    *collect_submodules("uvicorn"),
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "clr_loader",
    "pythonnet",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=webview_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TelaDesktop",
    icon=str(ROOT / "installer" / "icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(VERSION_FILE) if VERSION_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TelaDesktop",
)
