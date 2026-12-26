"""Connector-contract helper tests: account-namespaced ids, enumeration
scope, delta-token keys, fingerprint precedence.
Run: python tests/test_sources.py  (or pytest)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from photo_best_pick.sources import (SourceScope, change_fingerprint,  # noqa: E402
                                     delta_token_key, namespaced_id)


def test_same_item_id_two_accounts_never_collides():
    personal = namespaced_id("drive", "acct-personal", "file123")
    work = namespaced_id("drive", "acct-work", "file123")
    assert personal != work
    assert personal == "drive:acct-personal:file123"


def test_id_segments_cannot_forge_separators():
    forged = namespaced_id("onedrive", "acct", "drive:evil", "item")
    assert forged.count(":") == 3
    assert "drive%3Aevil" in forged


def test_scope_id_distinguishes_folder_from_root():
    folder = SourceScope("folder", "folder42")
    root = SourceScope("drive-root", "drive7")
    assert folder.scope_id == "folder:folder42"
    assert folder.scope_id != root.scope_id


def test_delta_token_key_includes_account_drive_and_scope():
    folder = SourceScope("folder", "folder42")
    root = SourceScope("drive-root", "drive7")
    a = delta_token_key("onedrive", "acct1", "drive7", folder)
    assert a != delta_token_key("onedrive", "acct2", "drive7", folder)
    assert a != delta_token_key("onedrive", "acct1", "drive7", root)
    assert a != delta_token_key("onedrive", "acct1", "drive9", folder)


def test_fingerprint_precedence_hash_then_ctag_then_size_mtime():
    assert change_fingerprint("abc", "ct", 10, "t") == \
        ("hash:abc", "content-hash")
    # md5Checksum absent -> fall through to cTag, not "changed forever"
    assert change_fingerprint("", "ct", 10, "t") == ("ctag:ct", "ctag")
    assert change_fingerprint("", "", 10, "t") == \
        ("size-mtime:10:t", "size-mtime")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
