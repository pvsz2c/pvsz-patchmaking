"""PvZ2C encrypted RTON helpers (Rijndael-CBC, 24-byte blocks)."""

from __future__ import annotations

import sys
from io import BytesIO
from pathlib import Path

_VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "pyvz2"
if str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

from pyvz2rijndael import RijndaelCBC  # noqa: E402
from pyvz2rton import JSONDecoder, RTONDecoder  # noqa: E402

# Public MD5 key used by PvZ2C RTON encryption.
RTON_KEY = "65bd1b2305f46eb2806b935aab7630bb"
_CIPHER = RijndaelCBC(key=RTON_KEY, block_size=24)


def decrypt_rton(blob: bytes) -> bytes:
    if len(blob) < 2 or blob[:2] != b"\x10\x00":
        raise ValueError("encrypted RTON must start with 10 00")
    plain = _CIPHER.decrypt(blob[2:])
    if not plain.startswith(b"RTON"):
        raise ValueError("decrypted payload is not RTON")
    return plain


def encrypt_rton(rton: bytes) -> bytes:
    if not rton.startswith(b"RTON"):
        raise ValueError("payload is not RTON")
    return b"\x10\x00" + _CIPHER.encrypt(rton)


def rton_to_json(rton: bytes) -> bytes:
    fp = BytesIO(rton)
    magic = fp.read(4)
    if magic != b"RTON":
        raise ValueError(f"not RTON (magic={magic!r})")
    decoder = RTONDecoder(repairFiles=False, ensureAscii=False, indent=b"    ")
    return decoder.parse_root_object(fp)


def json_to_rton(payload: bytes) -> bytes:
    return JSONDecoder().encode_root_object(BytesIO(payload))
