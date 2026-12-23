"""Latest-only PvZ2C RSB: plain 1bsr v4 with zstd RSG parts (flag 0x102)."""

from __future__ import annotations

import hashlib
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .zstdutil import (
    ALIGN,
    align_up,
    is_zstd_frame,
    zstd_compress,
    zstd_decompress_padded,
)

RSB_MAGIC = b"1bsr"
RSG_MAGIC = b"pgsr"
RSB_VERSION = 4
FLAG_RAW = 0
FLAG_STORED_RAW = 0x2  # init Global_Data: WAV payload kept uncompressed
FLAG_ZSTD = 0x102

RSLB_MAGIC = b"RSLB"
ZLIB_RSB_MAGIC = b"\xd4\xfe\xad\xde"


def u32(buf: bytes | bytearray | memoryview, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def put_u32(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into("<I", buf, off, value)


def _require_plain_rsb(data: bytes) -> None:
    if len(data) < 0x34:
        raise ValueError("file too small to be an RSB")
    magic = data[:4]
    if magic == RSLB_MAGIC:
        raise ValueError("legacy RSLB/LZMA container is not supported (latest-only)")
    if magic == ZLIB_RSB_MAGIC:
        raise ValueError("legacy zlib-RSB container is not supported (latest-only)")
    if magic != RSB_MAGIC:
        raise ValueError(f"not a plain 1bsr RSB (magic={magic!r})")
    version = u32(data, 4)
    if version != RSB_VERSION:
        raise ValueError(f"unsupported RSB version {version} (need {RSB_VERSION})")


@dataclass(frozen=True)
class Part:
    offset: int
    stored: int
    full: int
    data: bytes
    zstd: bool


@dataclass
class Group:
    index: int
    info_off: int
    name: str
    rsg_off: int
    length: int


def _read_part(data: bytes, rsg_off: int, off_f: int, st_f: int, full_f: int) -> Part:
    offset = u32(data, rsg_off + off_f)
    stored = u32(data, rsg_off + st_f)
    full = u32(data, rsg_off + full_f)
    if full == 0:
        return Part(offset, stored, full, b"", False)
    start = rsg_off + offset
    end = start + stored
    if start < 0 or end > len(data):
        raise ValueError(
            f"RSG part out of range (ro={rsg_off} off={offset} st={stored} len={len(data)})"
        )
    raw = data[start:end]
    if stored >= 4 and is_zstd_frame(raw):
        return Part(offset, stored, full, zstd_decompress_padded(raw, full), True)
    if stored != full:
        raise ValueError(
            "legacy/unknown codec "
            f"(stored {stored} vs full {full}, bytes {raw[:4].hex()}); latest-only zstd"
        )
    return Part(offset, stored, full, raw, False)


def list_groups(data: bytes) -> list[Group]:
    n = u32(data, 0x28)
    beg = u32(data, 0x2C)
    each = u32(data, 0x30)
    groups: list[Group] = []
    for i in range(n):
        g = beg + i * each
        name = data[g : g + 128].split(b"\x00", 1)[0].decode("latin1")
        groups.append(
            Group(
                index=i,
                info_off=g,
                name=name,
                rsg_off=u32(data, g + 128),
                length=u32(data, g + 132),
            )
        )
    return groups


def _patch_group_info(head: bytearray, group: Group, blk: bytes, pos: int) -> None:
    put_u32(head, group.info_off + 128, pos)
    put_u32(head, group.info_off + 132, len(blk))
    for k in range(0, 0x14, 4):
        put_u32(head, group.info_off + 0x8C + k, u32(blk, 0x10 + k))
    put_u32(head, group.info_off + 0xA0, u32(blk, 0x20))
    for k in range(0, 0x0C, 4):
        put_u32(head, group.info_off + 0xA4 + k, u32(blk, 0x28 + k))


def _rebuild(data: bytes, rewrite) -> tuple[bytes, int, int]:
    groups = list_groups(data)
    order = sorted(groups, key=lambda g: g.rsg_off)
    first = order[0].rsg_off if order else len(data)
    head = bytearray(data[:first])
    chunks: list[bytes] = [bytes(head)]
    pos = first
    rewritten = 0
    for group in order:
        blk, changed = rewrite(data, group)
        if changed:
            rewritten += 1
        _patch_group_info(head, group, blk, pos)
        chunks[0] = bytes(head)
        chunks.append(blk)
        pos += len(blk)
    if order:
        last = order[-1]
        trail = last.rsg_off + last.length
        if trail < len(data):
            chunks.append(data[trail:])
    return b"".join(chunks), len(groups), rewritten


def _decode_group(data: bytes, group: Group) -> tuple[Part, Part, int, int]:
    ro = group.rsg_off
    if data[ro : ro + 4] != RSG_MAGIC:
        raise ValueError(f"{group.name}: not an RSG (magic={data[ro:ro+4]!r})")
    data_off = u32(data, ro + 0x14)
    flags = u32(data, ro + 0x10)
    p0 = _read_part(data, ro, 0x18, 0x1C, 0x20)
    p1 = _read_part(data, ro, 0x28, 0x2C, 0x30)
    return p0, p1, data_off, flags


def _pack_raw_group(header: bytes, data_off: int, p0: bytes, p1: bytes) -> bytes:
    hdr = bytearray(header)
    put_u32(hdr, 0x10, FLAG_RAW)
    put_u32(hdr, 0x18, data_off)
    put_u32(hdr, 0x1C, len(p0))
    put_u32(hdr, 0x20, len(p0))
    put_u32(hdr, 0x28, data_off + len(p0))
    put_u32(hdr, 0x2C, len(p1))
    put_u32(hdr, 0x30, len(p1))
    blk = bytes(hdr) + p0 + p1
    pad = align_up(len(blk)) - len(blk)
    if pad:
        blk += b"\x00" * pad
    return blk


def _pack_zstd_group(
    header: bytes,
    data_off: int,
    p0: bytes,
    p1: bytes,
    level: int,
) -> bytes:
    hdr = bytearray(header)
    p0_frame = zstd_compress(p0, level) if p0 else b""
    p1_frame = zstd_compress(p1, level) if p1 else b""
    p0_stored = align_up(len(p0_frame)) if p0_frame else 0
    p1_stored = align_up(len(p1_frame)) if p1_frame else 0
    p0_off = data_off
    p1_off = data_off + p0_stored
    put_u32(hdr, 0x10, FLAG_ZSTD)
    put_u32(hdr, 0x18, p0_off)
    put_u32(hdr, 0x1C, p0_stored)
    put_u32(hdr, 0x20, len(p0))
    put_u32(hdr, 0x28, p1_off)
    put_u32(hdr, 0x2C, p1_stored)
    put_u32(hdr, 0x30, len(p1))
    body = bytearray(p0_stored + p1_stored)
    if p0_frame:
        body[0:len(p0_frame)] = p0_frame
    if p1_frame:
        body[p0_stored : p0_stored + len(p1_frame)] = p1_frame
    blk = bytes(hdr) + bytes(body)
    pad = align_up(len(blk)) - len(blk)
    if pad:
        blk += b"\x00" * pad
    return blk


def decompress_rsb(data: bytes) -> tuple[bytes, int, int]:
    """Rewrite zstd RSG groups to plain raw parts. Returns (bytes, groups, zstd_groups)."""
    _require_plain_rsb(data)

    def rewrite(src: bytes, group: Group) -> tuple[bytes, bool]:
        p0, p1, data_off, _flags = _decode_group(src, group)
        if not p0.zstd and not p1.zstd:
            return src[group.rsg_off : group.rsg_off + group.length], False
        header = src[group.rsg_off : group.rsg_off + data_off]
        return _pack_raw_group(header, data_off, p0.data, p1.data), True

    return _rebuild(data, rewrite)


def compress_rsb(data: bytes, level: int = 3) -> tuple[bytes, int, int]:
    """Zstd-compress raw RSG groups the 4.3 way. Returns (bytes, groups, compressed_groups)."""
    _require_plain_rsb(data)

    def rewrite(src: bytes, group: Group) -> tuple[bytes, bool]:
        p0, p1, data_off, flags = _decode_group(src, group)
        original = src[group.rsg_off : group.rsg_off + group.length]
        if p0.zstd or p1.zstd:
            return original, False
        if flags == FLAG_STORED_RAW:
            return original, False
        if not p0.data and not p1.data:
            return original, False
        header = src[group.rsg_off : group.rsg_off + data_off]
        return _pack_zstd_group(header, data_off, p0.data, p1.data, level), True

    return _rebuild(data, rewrite)


def _walk_name_tree(data: bytes, base: int) -> list[tuple[str, int, int, int]]:
    return [(name, kind, off, size) for name, kind, off, size, _meta in _walk_name_tree_meta(data, base)]


def _walk_name_tree_meta(data: bytes, base: int) -> list[tuple[str, int, int, int, int]]:
    items: list[tuple[str, int, int, int, int]] = []

    def walk(p: int, prefix: str) -> None:
        while True:
            x = u32(data, base + p * 4)
            ch = x & 0xFF
            off = x >> 8
            if off:
                walk(off, prefix)
            if ch == 0:
                o = base + p * 4 + 4
                items.append((prefix, u32(data, o), u32(data, o + 4), u32(data, o + 8), o))
                return
            prefix += chr(ch)
            p += 1

    walk(0, "")
    return items


def file_hashes(data: bytes) -> dict[str, str]:
    _require_plain_rsb(data)
    out: dict[str, str] = {}
    for group in list_groups(data):
        p0, p1, _data_off, _flags = _decode_group(data, group)
        tree_off = u32(data, group.rsg_off + 0x4C)
        for name, kind, off, size in _walk_name_tree(data, group.rsg_off + tree_off):
            src = p1.data if kind == 1 else p0.data
            chunk = src[off : off + size]
            if len(chunk) != size:
                raise ValueError(f"{group.name}|{name}: slice {len(chunk)} != {size}")
            out[f"{group.name}|{name}"] = hashlib.md5(chunk).hexdigest()
    return out


def update_autopools(data: bytes) -> bytes:
    """Keep AutoPool sizes in sync with uncompressed RSG group sizes.

    The game allocates each group from ``<Group>_AutoPool``. Growing a group
    without raising that pool overflows and segfaults on launch.
    """
    _require_plain_rsb(data)
    head = bytearray(data)
    groups = {group.name: group for group in list_groups(head)}
    count = u32(head, 0x48)
    begin = u32(head, 0x4C)
    each = u32(head, 0x50)
    if each < 136 or begin + count * each > len(head):
        raise ValueError("RSB AutoPool table is truncated")
    for i in range(count):
        entry = begin + i * each
        name = bytes(head[entry : entry + 128]).split(b"\x00", 1)[0].decode("latin1")
        if not name.endswith("_AutoPool"):
            continue
        group = groups.get(name[: -len("_AutoPool")])
        if group is None:
            continue
        p0, p1, data_off, _flags = _decode_group(head, group)
        if p0.zstd or p1.zstd:
            raise ValueError("AutoPool update needs an uncompressed RSB")
        if p1.full:
            put_u32(head, entry + 128, data_off + p0.full)
            put_u32(head, entry + 132, p1.full)
        else:
            put_u32(head, entry + 128, group.length)
            put_u32(head, entry + 132, 0)
    return bytes(head)


def inspect_rsb(data: bytes) -> dict:
    _require_plain_rsb(data)
    groups = []
    zstd_groups = 0
    raw_groups = 0
    stored_raw = 0
    for group in list_groups(data):
        p0, p1, data_off, flags = _decode_group(data, group)
        zstd = p0.zstd or p1.zstd
        if zstd:
            zstd_groups += 1
        elif flags == FLAG_STORED_RAW:
            stored_raw += 1
        else:
            raw_groups += 1
        groups.append(
            {
                "name": group.name,
                "flags": flags,
                "data_off": data_off,
                "length": group.length,
                "p0_full": p0.full,
                "p1_full": p1.full,
                "zstd": zstd,
            }
        )
    return {
        "size": len(data),
        "groups": len(groups),
        "zstd_groups": zstd_groups,
        "raw_groups": raw_groups,
        "stored_raw_groups": stored_raw,
        "items": groups,
    }


def is_rsb_smf_name(name: str) -> bool:
    lower = name.lower().replace("\\", "/")
    if not (lower.endswith(".rsb.smf") or lower.endswith(".rsb")):
        return False
    if lower.endswith(".rsb.tag.smf") or ".rsb.tag." in lower:
        return False
    return True


def load_rsb_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    _require_plain_rsb(data)
    return data


def md5_tag_bytes(payload: bytes) -> bytes:
    return hashlib.md5(payload).hexdigest().upper().encode("ascii")


def _write_tag_sidecar(out_path: Path, payload: bytes) -> None:
    name = out_path.name
    lower = name.lower()
    if lower.endswith(".rsb.smf"):
        tag = out_path.with_name(name[:-4] + ".tag.smf")
    elif lower.endswith(".rsb"):
        tag = out_path.with_suffix(".rsb.tag")
    else:
        return
    tag.write_bytes(md5_tag_bytes(payload))


def process_bytes(data: bytes, mode: str, level: int = 3, verify: bool = True) -> tuple[bytes, dict]:
    before = file_hashes(data) if verify else {}
    if mode == "decompress":
        out, groups, changed = decompress_rsb(data)
    elif mode == "compress":
        out, groups, changed = compress_rsb(data, level=level)
    else:
        raise ValueError(f"unknown mode {mode}")
    info = {
        "groups": groups,
        "changed": changed,
        "in_size": len(data),
        "out_size": len(out),
        "files": 0,
        "mismatch": 0,
    }
    if verify:
        after = file_hashes(out)
        mismatch = sum(1 for k, v in before.items() if after.get(k) != v)
        if len(before) != len(after):
            mismatch += abs(len(before) - len(after)) or 1
        info["files"] = len(after)
        info["mismatch"] = mismatch
        if mismatch:
            raise ValueError(f"verify failed: {mismatch} file hash mismatches")
    return out, info


def iter_apk_rsb(apk_path: Path):
    with zipfile.ZipFile(apk_path) as zf:
        names = [n for n in zf.namelist() if is_rsb_smf_name(n)]
        # Prefer assets/ when the same basename appears twice.
        chosen: dict[str, str] = {}
        for name in names:
            base = Path(name.replace("\\", "/")).name
            prev = chosen.get(base)
            if prev is None or "assets/" in name.replace("\\", "/").lower():
                chosen[base] = name
        if not chosen:
            raise ValueError(f"no *.rsb.smf files in {apk_path}")
        for base, name in chosen.items():
            yield base, zf.read(name)


def process_path(
    src: Path,
    dst: Path,
    mode: str,
    *,
    level: int = 3,
    verify: bool = True,
    write_tag: bool = False,
) -> list[dict]:
    src = Path(src)
    dst = Path(dst)
    results: list[dict] = []
    suffix = src.suffix.lower()
    if suffix in {".apk", ".zip"}:
        dst.mkdir(parents=True, exist_ok=True)
        for base, payload in iter_apk_rsb(src):
            out, info = process_bytes(payload, mode, level=level, verify=verify)
            out_path = dst / base
            out_path.write_bytes(out)
            if write_tag:
                _write_tag_sidecar(out_path, out)
            info["name"] = base
            info["out"] = str(out_path)
            results.append(info)
        return results

    data = load_rsb_bytes(src)
    out, info = process_bytes(data, mode, level=level, verify=verify)
    if dst.exists() and dst.is_dir():
        out_path = dst / src.name
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        out_path = dst
    out_path.write_bytes(out)
    if write_tag:
        _write_tag_sidecar(out_path, out)
    info["name"] = src.name
    info["out"] = str(out_path)
    results.append(info)
    return results
