"""Desktop wrapper (iteration 2): the same local web UI in a native window.

PyWebView shows the iteration-1 page in the OS webview (WebView2 on
Windows, WKWebView on macOS) while the engine runs in-process. There is
no second UI to maintain: the window points at the same localhost server
`top-picks serve` runs, bound to 127.0.0.1 on a free port, and closing
the window shuts the server down.

PyWebView is an optional extra so the core install stays light:

    pip install -e ".[desktop]"
    top-picks desktop
"""
from __future__ import annotations

import os
import sys
import threading
import urllib.request
from pathlib import Path

from .server import make_server

INSTALL_HINT = (
    "The desktop window needs PyWebView, which is an optional extra.\n"
    "Install it with:\n"
    '    pip install -e ".[desktop]"\n'
    "or keep using the browser version, which needs nothing extra:\n"
    "    top-picks serve"
)


class DesktopUnavailable(RuntimeError):
    """Raised when PyWebView is not installed."""


def unblock_bundle_files(root, remover=os.remove) -> int:
    """Clear the Windows Mark-of-the-Web (Zone.Identifier) from bundle files.

    A bundle downloaded as a zip and extracted with Explorer has every file
    marked as coming from the internet. .NET Framework then refuses to load
    Python.Runtime.dll (and the WebView2 assemblies) from that zone, which
    surfaces as "Failed to resolve Python.Runtime.Loader.Initialize" even
    though the DLL is present. Deleting each file's Zone.Identifier
    alternate data stream is the programmatic equivalent of right-click ->
    Properties -> Unblock. Best effort: files without the mark, or on a
    read-only folder, are skipped. Returns how many marks were cleared.
    """
    cleared = 0
    for path in Path(root).rglob("*"):
        if not path.is_file():
            continue
        try:
            remover(f"{path}:Zone.Identifier")
            cleared += 1
        except OSError:
            pass
    return cleared


def prepare_windows_runtime() -> None:
    """Make the frozen Windows bundle able to load pythonnet's .NET runtime.

    Must run before `import webview` (which imports clr). No-op unless this
    is a PyInstaller-frozen Windows build. The shipped
    TopPicks-<version>.exe.config (loadFromRemoteSources) is the primary
    fix; clearing the Mark-of-the-Web here covers the assemblies .NET loads
    after pythonnet starts, and pinning netfx keeps clr_loader on the
    .NET Framework runtime WinForms needs instead of probing for CoreCLR.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    os.environ.setdefault("PYTHONNET_RUNTIME", "netfx")
    unblock_bundle_files(Path(sys.executable).resolve().parent)


def load_webview():
    """Import PyWebView lazily so the CLI/engine never require it."""
    prepare_windows_runtime()
    try:
        import webview
    except ImportError as exc:
        raise DesktopUnavailable(INSTALL_HINT) from exc
    return webview


def wait_until_ready(url: str, timeout: float = 10.0) -> None:
    """Poll until the local server answers, so the window never opens
    onto a connection-refused page."""
    import time

    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"local server did not start at {url}")
            time.sleep(0.05)


def run_desktop(input_dir: str = "", output_dir: str = "",
                width: int = 1280, height: int = 860,
                webview_module=None) -> int:
    """Start the local server on a free port and show it in a window.

    Blocks until the window closes, then shuts the server down cleanly.
    `webview_module` is injectable for tests (a mock with create_window
    and start); production passes None and imports the real PyWebView.
    """
    webview = webview_module if webview_module is not None else load_webview()

    httpd, url = make_server(input_dir, output_dir, host="127.0.0.1", port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True,
                              name="top-picks-desktop-server")
    thread.start()
    try:
        wait_until_ready(url)
        webview.create_window("Top Picks", url, width=width, height=height,
                              min_size=(900, 600))
        webview.start()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    return 0
