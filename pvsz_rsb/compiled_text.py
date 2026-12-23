"""PopCap compiled-text codec matching C-editor / Sen.

Pipeline from sen_compiled_text.dart + sen_popcap_zlib.dart:
  Base64( [0x10, 0x00] + Rijndael-CBC( PopCap zlib(payload) ) )
PopCap zlib is 0xD4FEADDE + uint32le uncompressed size + zlib level 9.
"""

from __future__ import annotations

import base64
import struct
import zlib

from .rton_crypt import _CIPHER

_MAGIC = b"\xd4\xfe\xad\xde"


def is_plain_lawnstrings(data: bytes) -> bool:
    body = data
    while body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    return body.lstrip().startswith(b"[")


def is_compiled_text(data: bytes) -> bool:
    sample = data.strip()
    if not sample or is_plain_lawnstrings(data):
        return False
    try:
        raw = base64.b64decode(sample, validate=False)
    except Exception:
        return False
    return len(raw) > 2 and raw[:2] == b"\x10\x00"


def _popcap_zlib_compress(plain: bytes) -> bytes:
    return _MAGIC + struct.pack("<I", len(plain)) + zlib.compress(plain, 9)


def _popcap_zlib_decompress(data: bytes) -> bytes:
    if len(data) < 8 or data[:4] != _MAGIC:
        raise ValueError("compiled text payload is missing PopCap zlib magic")
    size = struct.unpack_from("<I", data, 4)[0]
    text = zlib.decompress(data[8:])
    if len(text) != size:
        raise ValueError(f"compiled text size {len(text)} != header {size}")
    return text


def encode_compiled_text(plain: bytes) -> bytes:
    compressed = _popcap_zlib_compress(plain)
    encrypted = _CIPHER.encrypt(compressed)
    return base64.b64encode(b"\x10\x00" + encrypted)


def decode_compiled_text(encoded: bytes) -> bytes:
    raw = base64.b64decode(encoded.strip())
    if len(raw) < 2:
        raise ValueError("compiled text is too small")
    plain = _CIPHER.decrypt(raw[2:])
    return _popcap_zlib_decompress(plain)


def prepare_lawnstrings_payload(raw_text: bytes, current_packed: bytes) -> bytes:
    """Store lawnstrings in the same form currently used by the RSG/SCG."""
    plain = raw_text if raw_text.startswith(b"\xef\xbb\xbf") else b"\xef\xbb\xbf" + raw_text
    if is_plain_lawnstrings(current_packed):
        return plain
    if is_compiled_text(current_packed):
        return encode_compiled_text(plain)
    raise ValueError("unsupported LAWNSTRINGS.TXT format in package")
