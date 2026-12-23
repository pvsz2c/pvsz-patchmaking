"""Parse and merge PvZ2C LAWNSTRINGS.TXT files."""

from __future__ import annotations

from collections import defaultdict, deque


def _parse_key_line(line: str) -> tuple[str, str] | None:
    """Return (key, same-line remainder) for a lawnstrings header line.

    Official files sometimes keep trailing spaces/tabs after ``]``, and a few
    entries put the value on the same line as the key.
    """
    if not line.startswith("["):
        return None
    end = line.find("]")
    if end < 2:
        return None
    key = line[1:end]
    if not key:
        return None
    return key, line[end + 1 :]


def parse_lawnstrings(data: bytes) -> list[tuple[str, str]]:
    text = data.decode("utf-8-sig")
    lines = text.splitlines()
    items: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        parsed = _parse_key_line(lines[i])
        if parsed is None:
            i += 1
            continue
        key, rest = parsed
        i += 1
        value_lines: list[str] = []
        if rest.strip():
            value_lines.append(rest)
        while i < len(lines) and _parse_key_line(lines[i]) is None:
            value_lines.append(lines[i])
            i += 1
        while value_lines and value_lines[-1] == "":
            value_lines.pop()
        items.append((key, "\n".join(value_lines)))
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


def _detect_newline(data: bytes) -> str:
    return "\r\n" if b"\r\n" in data else "\n"


def _encode_lawnstrings(text: str, newline: str, had_bom: bool) -> bytes:
    body = text.replace("\r\n", "\n").replace("\n", newline)
    payload = body.encode("utf-8")
    return (b"\xef\xbb\xbf" + payload) if had_bom else payload


def merge_lawnstrings(stock: bytes, translation: bytes) -> tuple[bytes, dict[str, int]]:
    """Replace translated values in the original stock text.

    Official LAWNSTRINGS.TXT is not a uniform ``[KEY] / value / blank`` list:
    some keys keep trailing spaces, some values sit on the key line, some
    entries have no blank separator, and some values are a single space.
    Rebuilding the file from parsed items drops those details and crashes
    the game, so replacements are written back into the stock layout.
    """
    stock_items = parse_lawnstrings(stock)
    trans_items = parse_lawnstrings(translation)
    pending: dict[str, deque[str]] = defaultdict(deque)
    dropped = 0
    for key, value in trans_items:
        if not is_stock_key(key):
            dropped += 1
            continue
        pending[key].append(value)

    newline = _detect_newline(stock)
    had_bom = stock.startswith(b"\xef\xbb\xbf")
    text = stock.decode("utf-8-sig")
    lines = text.split(newline)
    out: list[str] = []
    replaced = 0
    stock_keys_seen = 0
    i = 0
    while i < len(lines):
        parsed = _parse_key_line(lines[i])
        if parsed is None:
            out.append(lines[i])
            i += 1
            continue
        key, rest = parsed
        key_line = lines[i]
        i += 1
        value_lines: list[str] = []
        while i < len(lines) and _parse_key_line(lines[i]) is None:
            value_lines.append(lines[i])
            i += 1
        stock_keys_seen += 1
        if pending[key]:
            new_value = pending[key].popleft()
            replaced += 1
            trailing_blanks = 0
            core = list(value_lines)
            while core and core[-1] == "":
                core.pop()
                trailing_blanks += 1
            if rest.strip() and "\n" not in new_value:
                out.append(f"[{key}]{new_value}")
            else:
                out.append(f"[{key}]")
                if new_value:
                    out.extend(new_value.split("\n"))
            out.extend([""] * trailing_blanks)
        else:
            out.append(key_line)
            if rest.strip() and not value_lines:
                pass
            else:
                out.extend(value_lines)

    added = 0
    extras: list[str] = []
    for key, values in pending.items():
        for value in values:
            extras.append(f"[{key}]")
            if value:
                extras.extend(value.split("\n"))
            extras.append("")
            added += 1
    if extras:
        if out and out[-1] != "":
            out.append("")
        out.extend(extras)

    merged = _encode_lawnstrings(newline.join(out), newline, had_bom)
    stats = {
        "stock": len(stock_items),
        "translation": len(trans_items),
        "replaced": replaced,
        "added": added,
        "dropped_invalid_keys": dropped,
        "merged": stock_keys_seen + added,
    }
    return merged, stats
