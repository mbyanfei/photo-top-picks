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
# Face detection (OpenCV) is intentionally not bundled: it would add
# ~90 MB for an optional signal. The desktop app ranks without blink
# detection; `pip install -e ".[faces]"` + `top-picks serve` has it.
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
version = re.search(r'^version = "([^"]+)"',
                    (ROOT / "pyproject.toml").read_text(), re.M).group(1)
name = f"TopPicks-{version}"

a = Analysis(
    [str(ROOT / "packaging" / "desktop_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[],
    hiddenimports=["webview"],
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
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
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
