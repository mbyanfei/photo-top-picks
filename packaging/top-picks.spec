# PyInstaller spec for the Top Picks desktop app (iteration 2).
#
# Build (on the target OS — PyInstaller does not cross-compile):
#   pip install -e ".[desktop]" pyinstaller
#   pyinstaller packaging/top-picks.spec
# Output: dist/TopPicks-<version>/ (Windows: TopPicks-<version>.exe inside;
# macOS: TopPicks-<version>.app). Builds are UNSIGNED for now: Windows
# SmartScreen and macOS Gatekeeper will warn on first launch — see
# "Desktop app" in README.md for the click-through steps. Signing is a
# deliberate later decision (certificate / Apple Developer costs), not
# something this spec silently assumes.
#
# Windows startup crash fixed in v0.3.1: the downloaded zip's
# Mark-of-the-Web made .NET Framework refuse to load Python.Runtime.dll
# ("Failed to resolve Python.Runtime.Loader.Initialize") even though the
# DLL was bundled. Three layers now prevent it:
#   1. TopPicks-<version>.exe.config next to the exe enables
#      loadFromRemoteSources for this process only.
#   2. desktop.prepare_windows_runtime() clears Zone.Identifier marks
#      from the bundle before importing webview/clr.
#   3. collect_all() below bundles webview + pythonnet + clr_loader
#      whole (assemblies, runtime DLLs, platform submodules), instead of
#      relying on hiddenimports=["webview"] alone.
#
# Face detection (OpenCV) is intentionally not bundled: it would add
# ~90 MB for an optional signal. The desktop app ranks without blink
# detection; `pip install -e ".[faces]"` + `top-picks serve` has it.
import importlib.util
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
version = re.search(r'^version = "([^"]+)"',
                    (ROOT / "pyproject.toml").read_text(), re.M).group(1)
name = f"TopPicks-{version}"

datas, binaries, hiddenimports = [], [], ["webview"]
# pythonnet/clr_loader exist only on Windows (pywebview's WinForms
# backend); on macOS pywebview uses PyObjC instead. Collect whatever is
# installed so the same spec builds on both.
for package in ("webview", "pythonnet", "clr_loader"):
    if importlib.util.find_spec(package) is not None:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
        datas += pkg_datas
        binaries += pkg_binaries
        hiddenimports += pkg_hidden
if sys.platform == "win32":
    # The clr hook is what pulls Python.Runtime.dll into the bundle;
    # naming it explicitly keeps that true even if static analysis of
    # webview's lazy platform import changes.
    hiddenimports += ["clr", "webview.platforms.winforms",
                      "webview.platforms.edgechromium"]

a = Analysis(
    [str(ROOT / "packaging" / "desktop_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["cv2"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=name,
    debug=False,
    strip=False,
    upx=False,
    console=False,  # windowed app; no terminal window behind it
)
# The .exe.config must sit next to the exe, not in _internal where
# PyInstaller 6 puts datas — so it goes into COLLECT as a root-level
# TOC entry, renamed to match the versioned exe name. COLLECT takes
# each positional arg as a TOC (list of 3-tuples), so extra_toc is
# passed as one list arg — splatting it (*extra_toc) made COLLECT
# iterate the tuple's strings and crash normalize_toc in v0.3.1 CI.
extra_toc = []
if sys.platform == "win32":
    extra_toc = [(f"{name}.exe.config",
                  str(ROOT / "packaging" / "TopPicks.exe.config"), "DATA")]
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    extra_toc,
    strip=False,
    upx=False,
    name=name,
)
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{name}.app",
        bundle_identifier="com.top-picks.desktop",
        info_plist={"CFBundleShortVersionString": version,
                    "NSHighResolutionCapable": True},
    )
