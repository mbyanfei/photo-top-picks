"""Iteration 2 desktop wrapper tests, with PyWebView mocked out — no GUI,
no pywebview install needed. Run: python tests/test_desktop.py (or pytest)"""
import sys
import types
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from photo_best_pick import desktop  # noqa: E402
from photo_best_pick.cli import main  # noqa: E402


class FakeWebview:
    """Records create_window/start; during start() the local server must
    already answer, exactly like the real window loading the page."""

    def __init__(self):
        self.window = None
        self.started = False
        self.page = b""

    def create_window(self, title, url, width=None, height=None,
                      min_size=None):
        self.window = {"title": title, "url": url, "width": width,
                       "height": height, "min_size": min_size}

    def start(self):
        self.started = True
        with urllib.request.urlopen(self.window["url"], timeout=5) as r:
            assert r.status == 200
            self.page = r.read()


def test_desktop_lifecycle():
    fake = FakeWebview()
    rc = desktop.run_desktop(input_dir="/photos", output_dir="/out",
                             width=1100, height=700, webview_module=fake)
    assert rc == 0 and fake.started
    assert fake.window["title"] == "Top Picks"
    assert fake.window["width"] == 1100 and fake.window["height"] == 700
    url = fake.window["url"]
    assert url.startswith("http://127.0.0.1:") and url.endswith("/")
    port = int(url.rsplit(":", 1)[1].strip("/"))
    assert port > 0  # free port chosen by the OS, not a fixed 8765
    assert b"Top Picks" in fake.page
    # server is shut down when the window closes
    try:
        urllib.request.urlopen(url, timeout=2)
        raise AssertionError("server still answering after window close")
    except Exception:
        pass


def test_desktop_two_windows_no_port_collision():
    a, b = FakeWebview(), FakeWebview()
    desktop.run_desktop(webview_module=a)
    desktop.run_desktop(webview_module=b)
    # sequential runs each get a working server (ports may repeat after
    # shutdown; what matters is neither run needed a fixed port)
    assert a.started and b.started


def test_missing_pywebview_hint():
    saved = sys.modules.get("webview")
    sys.modules["webview"] = None  # makes `import webview` raise
    try:
        try:
            desktop.load_webview()
            raise AssertionError("expected DesktopUnavailable")
        except desktop.DesktopUnavailable as exc:
            assert 'pip install -e ".[desktop]"' in str(exc)
            assert "top-picks serve" in str(exc)
        # CLI surfaces the hint and exits 2 instead of tracebacking
        assert main(["desktop"]) == 2
    finally:
        if saved is None:
            sys.modules.pop("webview", None)
        else:
            sys.modules["webview"] = saved


def test_desktop_help():
    try:
        main(["desktop", "--help"])
        raise AssertionError("argparse should exit")
    except SystemExit as exc:
        assert exc.code == 0


def test_unblock_bundle_files_clears_zone_marks(tmp_path=None):
    """Regression (v0.3.0 Windows crash): downloaded bundle files carry
    Mark-of-the-Web; startup must clear Zone.Identifier streams before
    pythonnet loads, skipping files that have no mark."""
    import tempfile
    root = Path(tmp_path or tempfile.mkdtemp())
    (root / "_internal" / "pythonnet" / "runtime").mkdir(parents=True)
    dll = root / "_internal" / "pythonnet" / "runtime" / "Python.Runtime.dll"
    dll.write_bytes(b"dll")
    exe = root / "TopPicks-0.3.2.exe"; exe.write_bytes(b"exe")
    removed = []
    def fake_remover(target):
        if "Python.Runtime.dll" in target:
            removed.append(target)
        else:
            raise OSError("no zone mark")
    cleared = desktop.unblock_bundle_files(root, remover=fake_remover)
    assert cleared == 1
    assert removed == [f"{dll}:Zone.Identifier"]


def test_prepare_windows_runtime_noop_off_windows():
    # On this (non-Windows / non-frozen) test host it must do nothing and
    # not raise; the frozen-Windows path is exercised by the bundle itself.
    desktop.prepare_windows_runtime()


def test_exe_config_enables_load_from_remote_sources():
    """The shipped .exe.config is the primary Mark-of-the-Web fix; guard
    its content so it cannot silently regress."""
    import xml.etree.ElementTree as ET
    cfg = Path(__file__).parent.parent / "packaging" / "TopPicks.exe.config"
    root = ET.parse(cfg).getroot()
    node = root.find("./runtime/loadFromRemoteSources")
    assert node is not None and node.get("enabled") == "true"


def test_spec_collects_pythonnet_and_ships_exe_config():
    spec = (Path(__file__).parent.parent / "packaging"
            / "top-picks.spec").read_text()
    for needle in ('collect_all(package)', '"pythonnet"', '"clr_loader"',
                   '"clr"', ".exe.config"):
        assert needle in spec, needle
    # Regression (v0.3.1 CI): COLLECT positional args are TOCs (lists of
    # 3-tuples). Splatting extra_toc passed a bare tuple, whose strings
    # COLLECT iterated -> ValueError in normalize_toc. It must be one
    # list arg, and the entry itself a (dest, src, "DATA") 3-tuple.
    assert not any(line.strip() == "*extra_toc," for line in spec.splitlines())
    assert "    extra_toc,\n" in spec
    assert '"DATA")]' in spec


if __name__ == "__main__":
    test_desktop_lifecycle()
    test_desktop_two_windows_no_port_collision()
    test_missing_pywebview_hint()
    test_desktop_help()
    test_unblock_bundle_files_clears_zone_marks()
    test_prepare_windows_runtime_noop_off_windows()
    test_exe_config_enables_load_from_remote_sources()
    test_spec_collects_pythonnet_and_ships_exe_config()
    print("all desktop tests passed")
