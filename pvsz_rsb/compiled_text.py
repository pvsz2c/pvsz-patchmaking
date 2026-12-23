"""PopCap compiled-text encode/decode used by PvZ2C lawnstrings."""

from __future__ import annotations

import base64
import struct
import zlib

from .rton_crypt import _CIPHER

_MAGIC = b"\xd4\xfe\xad\xde"


def is_plain_lawnstrings(data: bytes) -> bool:
    body = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    return body.lstrip().startswith(b"[")


def encode_compiled_text(plain: bytes) -> bytes:
    if not plain.startswith(b"\xef\xbb\xbf"):
        plain = b"\xef\xbb\xbf" + plain
    payload = _MAGIC + struct.pack("<I", len(plain)) + zlib.compress(plain)
    encrypted = _CIPHER.encrypt(payload)
    return base64.b64encode(b"\x10\x00" + encrypted)


def decode_compiled_text(encoded: bytes) -> bytes:
    raw = base64.b64decode(encoded)
    if len(raw) < 2 or raw[:2] != b"\x10\x00":
        raise ValueError("compiled text must start with 10 00 after Base64 decode")
    plain = _CIPHER.decrypt(raw[2:])
    if len(plain) < 8 or plain[:4] != _MAGIC:
        raise ValueError("compiled text payload has unexpected magic")
    size = struct.unpack_from("<I", plain, 4)[0]
    text = zlib.decompress(plain[8:])
    if len(text) != size:
        raise ValueError(f"compiled text size {len(text)} != header {size}")
    return text


def prepare_lawnstrings_payload(raw_text: bytes, current_packed: bytes) -> bytes:
    """Return bytes that match the format currently stored in the RSG."""
    plain = raw_text if raw_text.startswith(b"\xef\xbb\xbf") else b"\xef\xbb\xbf" + raw_text
    if is_plain_lawnstrings(current_packed):
        return plain
    return encode_compiled_text(plain)
