from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pvsz_rsb.rsb import compress_rsb, decompress_rsb, file_hashes, inspect_rsb

APK = Path(
    r"C:\Users\CyberSteve777\PycharmProjects\PythonProject"
    r"\patch-area\broken-userdata\pvz2c_360_4.3.2_1925-broken-userdata.apk"
)
DYNAMIC_ZSTD = Path(r"C:\Users\CyberSteve777\Downloads\dynamic_1.rsb.smf")
DYNAMIC_RAW = Path(r"C:\Users\CyberSteve777\Downloads\dynamic.rsb.smf")


def _luaact_bytes() -> bytes:
    with zipfile.ZipFile(APK) as zf:
        return zf.read("assets/LuaAct.rsb.smf")


def test_luaact_roundtrip() -> None:
    src = _luaact_bytes()
    info = inspect_rsb(src)
    assert info["zstd_groups"] == info["groups"]
    plain, groups, changed = decompress_rsb(src)
    assert changed == groups
    h0 = file_hashes(src)
    h1 = file_hashes(plain)
    assert h0 == h1
    packed, _, packed_n = compress_rsb(plain)
    assert packed_n == groups
    h2 = file_hashes(packed)
    assert h0 == h2
    plain2, _, changed2 = decompress_rsb(packed)
    assert changed2 == groups
    assert file_hashes(plain2) == h0


def test_reject_legacy_magic() -> None:
    try:
        decompress_rsb(b"RSLB" + b"\x00" * 60)
    except ValueError as exc:
        assert "legacy" in str(exc).lower()
    else:
        raise AssertionError("RSLB should be rejected")


if __name__ == "__main__":
    test_reject_legacy_magic()
    if APK.exists():
        test_luaact_roundtrip()
        print("LuaAct roundtrip OK")
    else:
        print("APK missing, skipped LuaAct")
    if DYNAMIC_ZSTD.exists():
        src = DYNAMIC_ZSTD.read_bytes()
        plain, _, _ = decompress_rsb(src)
        packed, _, _ = compress_rsb(plain)
        assert file_hashes(src) == file_hashes(plain) == file_hashes(packed)
        print("dynamic_1 roundtrip OK")
    if DYNAMIC_RAW.exists():
        raw = DYNAMIC_RAW.read_bytes()
        packed, _, changed = compress_rsb(raw)
        assert changed > 0
        assert file_hashes(raw) == file_hashes(packed)
        print("dynamic raw compress OK")
    print("all tests passed")
