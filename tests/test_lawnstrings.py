from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pvsz_rsb.lawnstrings import merge_lawnstrings, parse_lawnstrings, serialize_lawnstrings


SAMPLE = (
    "\ufeff[PEAVINE] \r\n"
    "Peavine\r\n"
    "\r\n"
    "[ELECTRICPEASHOOTER_TOOLTIP]电能豌豆发射子弹\r\n"
    "\r\n"
    "[NOT_IN_OPEN_CONDITION]\t\r\n"
    "Locked\r\n"
    "\r\n"
).encode("utf-8")


def test_parse_trailing_space_and_same_line_value() -> None:
    items = dict(parse_lawnstrings(SAMPLE))
    assert items["PEAVINE"] == "Peavine"
    assert items["ELECTRICPEASHOOTER_TOOLTIP"] == "电能豌豆发射子弹"
    assert items["NOT_IN_OPEN_CONDITION"] == "Locked"


def test_merge_keeps_quirky_stock_keys() -> None:
    translation = (
        "\ufeff[PEAVINE] \r\n"
        "Гороховая лоза\r\n"
        "\r\n"
    ).encode("utf-8")
    merged, stats = merge_lawnstrings(SAMPLE, translation)
    items = dict(parse_lawnstrings(merged))
    assert items["PEAVINE"] == "Гороховая лоза"
    assert items["ELECTRICPEASHOOTER_TOOLTIP"] == "电能豌豆发射子弹"
    assert stats["replaced"] == 1
    roundtrip = dict(parse_lawnstrings(serialize_lawnstrings(parse_lawnstrings(SAMPLE))))
    assert set(roundtrip) == {"PEAVINE", "ELECTRICPEASHOOTER_TOOLTIP", "NOT_IN_OPEN_CONDITION"}


def test_merge_preserves_stock_layout() -> None:
    stock = (
        "\ufeff[KEEP_ME]\r\n"
        "stock value\r\n"
        "[NEXT]\r\n"
        " \r\n"
        "[PEAVINE] \r\n"
        "豌豆藤蔓\r\n"
        "\r\n"
    ).encode("utf-8")
    translation = (
        "\ufeff[NEXT]\r\n"
        "дальше\r\n"
        "\r\n"
        "[PEAVINE]\r\n"
        "Гороховая лоза\r\n"
        "\r\n"
    ).encode("utf-8")
    merged, stats = merge_lawnstrings(stock, translation)
    text = merged.decode("utf-8-sig")
    assert "[KEEP_ME]\r\nstock value\r\n[NEXT]\r\n" in text
    assert "дальше\r\n[PEAVINE]" in text
    assert stats["replaced"] == 2
    items = dict(parse_lawnstrings(merged))
    assert items["KEEP_ME"] == "stock value"
    assert items["NEXT"] == "дальше"
    assert items["PEAVINE"] == "Гороховая лоза"


if __name__ == "__main__":
    test_parse_trailing_space_and_same_line_value()
    test_merge_keeps_quirky_stock_keys()
    test_merge_preserves_stock_layout()
    print("lawnstrings tests passed")
