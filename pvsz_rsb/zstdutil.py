"""Zstandard helpers for PopCap RSG parts (one frame + zero pad)."""

from __future__ import annotations

import zstandard

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
ZSTD_MAGIC_LE = 0xFD2FB528
ALIGN = 4096

_cctx_cache: dict[int, zstandard.ZstdCompressor] = {}
_dctx = zstandard.ZstdDecompressor()


def align_up(n: int, align: int = ALIGN) -> int:
    return (n + align - 1) // align * align


def is_zstd_frame(data: bytes) -> bool:
    return len(data) >= 4 and data[:4] == ZSTD_MAGIC


def zstd_frame_compressed_size(data: bytes) -> int:
    """Byte length of the first Zstandard frame (RFC 8878)."""
    if len(data) < 5:
        raise ValueError("zstd: truncated frame")
    if int.from_bytes(data[:4], "little") != ZSTD_MAGIC_LE:
        raise ValueError(f"zstd: not a Zstandard frame (magic={data[:4].hex()})")
    p = 4
    descriptor = data[p]
    p += 1
    content_size_flag = descriptor >> 6
    single_segment = (descriptor >> 5) & 1 == 1
    if (descriptor >> 3) & 1:
        raise ValueError("zstd: reserved frame header bit is set")
    has_checksum = (descriptor >> 2) & 1 == 1
    dictionary_id_size = (0, 1, 2, 4)[descriptor & 3]

    if not single_segment:
        if p >= len(data):
            raise ValueError("zstd: truncated frame header")
        p += 1  # window descriptor
    p += dictionary_id_size

    if content_size_flag == 0:
        content_size_bytes = 1 if single_segment else 0
    else:
        content_size_bytes = (0, 2, 4, 8)[content_size_flag]
    p += content_size_bytes
    if p > len(data):
        raise ValueError("zstd: truncated frame header")

    last = False
    while not last:
        if p + 3 > len(data):
            raise ValueError("zstd: truncated block header")
        header = data[p] | (data[p + 1] << 8) | (data[p + 2] << 16)
        p += 3
        last = header & 1 == 1
        block_type = (header >> 1) & 3
        size = header >> 3
        if block_type == 1:  # RLE
            if p + 1 > len(data):
                raise ValueError("zstd: truncated RLE block")
            p += 1
        elif block_type in (0, 2):
            if p + size > len(data):
                raise ValueError("zstd: truncated block")
            p += size
        else:
            raise ValueError("zstd: reserved block type")
    if has_checksum:
        if p + 4 > len(data):
            raise ValueError("zstd: truncated content checksum")
        p += 4
    return p


def zstd_decompress_padded(raw: bytes, expected: int) -> bytes:
    frame_size = zstd_frame_compressed_size(raw)
    out = _dctx.decompress(raw[:frame_size], max_output_size=expected)
    if len(out) != expected:
        raise ValueError(f"zstd size {len(out)} != header {expected}")
    return out


def zstd_compress(raw: bytes, level: int = 3) -> bytes:
    cctx = _cctx_cache.get(level)
    if cctx is None:
        cctx = zstandard.ZstdCompressor(level=level)
        _cctx_cache[level] = cctx
    return cctx.compress(raw)
