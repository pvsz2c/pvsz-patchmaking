"""Extract and replace named files inside latest PvZ2C RSB groups."""

from __future__ import annotations

from .rsb import (
    _decode_group,
    _pack_raw_group,
    _rebuild,
    _require_plain_rsb,
    _walk_name_tree_meta,
    decompress_rsb,
    inspect_rsb,
    list_groups,
    put_u32,
    u32,
    update_autopools,
)
from .zstdutil import align_up


def normalize_name(name: str) -> str:
    return name.replace("/", "\\").upper()


def ensure_raw_rsb(data: bytes) -> bytes:
    _require_plain_rsb(data)
    info = inspect_rsb(data)
    if info["zstd_groups"]:
        raw, _groups, _changed = decompress_rsb(data)
        return raw
    return data


def list_group_files(data: bytes, group_name: str) -> list[tuple[str, int, int, int]]:
    raw = ensure_raw_rsb(data)
    group = _find_group(raw, group_name)
    tree_off = u32(raw, group.rsg_off + 0x4C)
    return [
        (name, kind, off, size)
        for name, kind, off, size, _meta in _walk_name_tree_meta(raw, group.rsg_off + tree_off)
    ]


def find_files_by_basename(data: bytes, basename: str) -> list[tuple[str, str]]:
    """Return (group, path) pairs whose file name matches basename."""
    raw = ensure_raw_rsb(data)
    want = basename.replace("/", "\\").split("\\")[-1].upper()
    hits: list[tuple[str, str]] = []
    for group in list_groups(raw):
        tree_off = u32(raw, group.rsg_off + 0x4C)
        for name, _kind, _off, _size, _meta in _walk_name_tree_meta(raw, group.rsg_off + tree_off):
            if name.replace("/", "\\").split("\\")[-1].upper() == want:
                hits.append((group.name, name))
    return hits


def replace_group_files(data: bytes, group_name: str, replacements: dict[str, bytes]) -> bytes:
    """Replace files in one RSG group and rebuild the RSB.

    Files that still fit in their original 4 KB slot are overwritten in place.
    Larger files rebuild that group's resident/GPU part with 4 KB alignment.
    """
    raw = ensure_raw_rsb(data)
    wanted = {normalize_name(name): payload for name, payload in replacements.items()}

    def rewrite(src: bytes, group) -> tuple[bytes, bool]:
        original = src[group.rsg_off : group.rsg_off + group.length]
        if group.name != group_name:
            p0, p1, _data_off, _flags = _decode_group(src, group)
            if p0.zstd or p1.zstd:
                header = src[group.rsg_off : group.rsg_off + u32(src, group.rsg_off + 0x14)]
                return _pack_raw_group(header, u32(src, group.rsg_off + 0x14), p0.data, p1.data), True
            return original, False

        p0, p1, data_off, _flags = _decode_group(src, group)
        header = bytearray(src[group.rsg_off : group.rsg_off + data_off])
        tree_off = u32(header, 0x4C)
        entries = _walk_name_tree_meta(header, tree_off)
        parts = {0: bytearray(p0.data), 1: bytearray(p1.data)}
        changed = False
        rebuild_parts: set[int] = set()

        by_part: dict[int, list[tuple[str, int, int, int, int]]] = {0: [], 1: []}
        for item in entries:
            by_part[1 if item[1] == 1 else 0].append(item)

        for kind, items in by_part.items():
            items_sorted = sorted(items, key=lambda it: it[2])
            for idx, (name, _kind, off, size, meta) in enumerate(items_sorted):
                key = normalize_name(name)
                if key not in wanted:
                    continue
                new = wanted[key]
                next_off = items_sorted[idx + 1][2] if idx + 1 < len(items_sorted) else len(parts[kind])
                slot = max(next_off - off, size)
                if len(new) <= slot:
                    buf = parts[kind]
                    if off + slot > len(buf):
                        buf.extend(b"\x00" * (off + slot - len(buf)))
                    buf[off : off + slot] = new + b"\x00" * (slot - len(new))
                    put_u32(header, meta + 8, len(new))
                    changed = True
                else:
                    rebuild_parts.add(kind)
                    changed = True

        if rebuild_parts:
            for kind in rebuild_parts:
                items_sorted = sorted(by_part[kind], key=lambda it: it[2])
                rebuilt = bytearray()
                for name, _kind, _off, size, meta in items_sorted:
                    key = normalize_name(name)
                    payload = wanted.get(key)
                    if payload is None:
                        payload = bytes(parts[kind][_off : _off + size])
                    # Sen packs every RSG file on a 4 KB boundary, including trailing pad.
                    pad = align_up(len(rebuilt)) - len(rebuilt)
                    if pad:
                        rebuilt.extend(b"\x00" * pad)
                    new_off = len(rebuilt)
                    rebuilt.extend(payload)
                    file_pad = align_up(len(payload)) - len(payload)
                    if file_pad:
                        rebuilt.extend(b"\x00" * file_pad)
                    put_u32(header, meta + 4, new_off)
                    put_u32(header, meta + 8, len(payload))
                parts[kind] = rebuilt

        if not changed:
            return original, False
        packed = _pack_raw_group(bytes(header), data_off, bytes(parts[0]), bytes(parts[1]))
        return packed, True

    out, _groups, _changed = _rebuild(raw, rewrite)
    missing = []
    for name in wanted:
        found = False
        for group in list_groups(out):
            if group.name != group_name:
                continue
            tree_off = u32(out, group.rsg_off + 0x4C)
            for item_name, _kind, _off, _size, _meta in _walk_name_tree_meta(out, group.rsg_off + tree_off):
                if normalize_name(item_name) == name:
                    found = True
                    break
        if not found:
            missing.append(name)
    if missing:
        raise FileNotFoundError(f"{group_name}: missing files {missing}")
    return update_autopools(out)


def _find_group(data: bytes, group_name: str):
    for group in list_groups(data):
        if group.name == group_name:
            return group
    raise FileNotFoundError(f"RSB group not found: {group_name}")
