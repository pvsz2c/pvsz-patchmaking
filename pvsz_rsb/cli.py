"""CLI for latest-only PvZ2C RSB zstd compress/decompress."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .rsb import inspect_rsb, iter_apk_rsb, load_rsb_bytes, process_path


def _print_info(name: str, data: bytes, verbose: bool) -> None:
    info = inspect_rsb(data)
    print(
        f"{name}: {info['size']} bytes, {info['groups']} groups "
        f"(zstd {info['zstd_groups']}, raw {info['raw_groups']}, "
        f"stored-raw {info['stored_raw_groups']})"
    )
    if not verbose:
        return
    for item in info["items"]:
        kind = "zstd" if item["zstd"] else f"flags=0x{item['flags']:x}"
        print(
            f"  {item['name']}: {kind} dataOff={item['data_off']} "
            f"len={item['length']} p0={item['p0_full']} p1={item['p1_full']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compress/decompress latest PvZ2C RSBs (1bsr v4 + zstd flag 0x102)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info", help="show group compression state")
    p_info.add_argument("src", type=Path)
    p_info.add_argument("-v", "--verbose", action="store_true", help="list every group")

    for cmd in ("decompress", "compress"):
        p = sub.add_parser(cmd, help=f"{cmd} latest RSB / SMF / APK assets")
        p.add_argument("src", type=Path)
        p.add_argument("dst", type=Path)
        p.add_argument("--level", type=int, default=3, help="zstd level for compress")
        p.add_argument("--no-verify", action="store_true")
        p.add_argument("--tag", action="store_true", help="write .rsb.tag.smf MD5 sidecar")

    args = parser.parse_args(argv)
    src: Path = args.src
    if not src.exists():
        print(f"not found: {src}", file=sys.stderr)
        return 1

    if args.cmd == "info":
        suffix = src.suffix.lower()
        if suffix in {".apk", ".zip"}:
            for base, payload in iter_apk_rsb(src):
                _print_info(base, payload, args.verbose)
        else:
            _print_info(src.name, load_rsb_bytes(src), args.verbose)
        return 0

    results = process_path(
        src,
        args.dst,
        args.cmd,
        level=args.level,
        verify=not args.no_verify,
        write_tag=args.tag,
    )
    bad = 0
    for info in results:
        status = "verified OK" if info["mismatch"] == 0 else f"VERIFY FAILED: {info['mismatch']}"
        if args.no_verify:
            status = "unverified"
        print(
            f"{info['name']}: groups {info['groups']} (rewrote {info['changed']})  "
            f"{info['in_size']} -> {info['out_size']}  files {info['files']}  {status}"
        )
        if info["mismatch"]:
            bad += 1
    return 2 if bad else 0
