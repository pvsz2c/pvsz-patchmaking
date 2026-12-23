"""Parse and merge PvZ2C LAWNSTRINGS.TXT files."""

from __future__ import annotations

from collections import defaultdict, deque


def parse_lawnstrings(data: bytes) -> list[tuple[str, str]]:
    text = data.decode("utf-8-sig")
    lines = text.splitlines()
    items: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("[") and line.endswith("]"):
            key = line[1:-1]
            i += 1
            value_lines: list[str] = []
            while i < len(lines) and not (lines[i].startswith("[") and lines[i].endswith("]")):
                value_lines.append(lines[i])
                i += 1
            while value_lines and value_lines[-1] == "":
                value_lines.pop()
            items.append((key, "\n".join(value_lines)))
        else:
            i += 1
    return items


def serialize_lawnstrings(items: list[tuple[str, str]]) -> bytes:
    chunks = ["\ufeff"]
    for key, value in items:
        chunks.append(f"[{key}]\r\n")
        if value:
            chunks.append(value.replace("\n", "\r\n"))
            chunks.append("\r\n")
        chunks.append("\r\n")
    return "".join(chunks).encode("utf-8")


def is_stock_key(key: str) -> bool:
    return bool(key) and all(ord(ch) < 128 for ch in key)


def merge_lawnstrings(stock: bytes, translation: bytes) -> tuple[bytes, dict[str, int]]:
    stock_items = parse_lawnstrings(stock)
    trans_items = parse_lawnstrings(translation)
    pending: dict[str, deque[str]] = defaultdict(deque)
    extras: list[tuple[str, str]] = []
    dropped = 0
    for key, value in trans_items:
        if not is_stock_key(key):
            dropped += 1
            continue
        pending[key].append(value)

    merged: list[tuple[str, str]] = []
    replaced = 0
    for key, stock_value in stock_items:
        if pending[key]:
            merged.append((key, pending[key].popleft()))
            replaced += 1
        else:
            merged.append((key, stock_value))

    added = 0
    for key, values in pending.items():
        for value in values:
            extras.append((key, value))
            added += 1
    merged.extend(extras)
    stats = {
        "stock": len(stock_items),
        "translation": len(trans_items),
        "replaced": replaced,
        "added": added,
        "dropped_invalid_keys": dropped,
        "merged": len(merged),
    }
    return serialize_lawnstrings(merged), stats
