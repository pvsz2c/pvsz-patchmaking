"""Patch latest Archiver2c/pvz2c-rsb dynamic/init packages for the RU lawnstrings server."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from pvsz_rsb.rsb import compress_rsb, file_hashes, list_groups, _decode_group, _walk_name_tree, u32
from pvsz_rsb.rsg_files import ensure_raw_rsb, find_files_by_basename, replace_group_files
from pvsz_rsb.rton_crypt import decrypt_rton, rton_to_json
from pvsz_rsb.serverconfig import patch_serverconfig_rton, version_without_build

SOURCE_REPO = "Archiver2c/pvz2c-rsb"
FONT_NAMES = ("FZSEJW.TTF", "FZY4JW.TTF", "FZKATJW.TTF")
GPG = os.environ.get("GPG_BIN", "gpg")


def _github_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "pvsz-patchmaking"})
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))


def latest_release() -> dict:
    return _github_json(f"https://api.github.com/repos/{SOURCE_REPO}/releases/latest")


def download_asset(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "pvsz-patchmaking", "Accept": "application/octet-stream"})
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)


def decrypt_fonts(dest_dir: Path) -> dict[str, Path]:
    passphrase = os.environ.get("GPG_PASSPHRASE")
    if not passphrase:
        raise SystemExit("GPG_PASSPHRASE is not set")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for name in FONT_NAMES:
        src = ROOT / f"{name}.gpg"
        if not src.is_file():
            raise FileNotFoundError(src)
        dst = dest_dir / name
        subprocess.run(
            [
                GPG,
                "--batch",
                "--yes",
                "--pinentry-mode",
                "loopback",
                "--passphrase",
                passphrase,
                "--decrypt",
                "--output",
                str(dst),
                str(src),
            ],
            check=True,
        )
        out[name] = dst
    return out


def _group_file_bytes(data: bytes, group_name: str, file_name: str) -> bytes:
    raw = ensure_raw_rsb(data)
    want = file_name.replace("/", "\\").upper()
    for group in list_groups(raw):
        if group.name != group_name:
            continue
        p0, p1, _data_off, _flags = _decode_group(raw, group)
        tree_off = u32(raw, group.rsg_off + 0x4C)
        for name, kind, off, size in _walk_name_tree(raw, group.rsg_off + tree_off):
            if name.replace("/", "\\").upper() == want:
                src = p1.data if kind == 1 else p0.data
                return src[off : off + size]
    raise FileNotFoundError(f"{group_name}|{file_name}")


def patch_dynamic(src: Path, dst: Path, version: str) -> None:
    raw = ensure_raw_rsb(src.read_bytes())
    blob = _group_file_bytes(raw, "Packages", r"PACKAGES\SERVERCONFIG.RTON")
    patched_blob = patch_serverconfig_rton(blob, version)
    rebuilt = replace_group_files(raw, "Packages", {r"PACKAGES\SERVERCONFIG.RTON": patched_blob})
    packed, _groups, _changed = compress_rsb(rebuilt)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(packed)
    check = json.loads(rton_to_json(decrypt_rton(_group_file_bytes(packed, "Packages", r"PACKAGES\SERVERCONFIG.RTON"))))
    urls = []
    for obj in check.get("objects", []):
        if obj.get("objclass") == "LawnStringServerConfig":
            urls.extend(str(v) for v in obj.get("objdata", {}).values() if isinstance(v, str))
    expected = f"https://pvsz2c.github.io/pvz2c-localization/{version}/ru/"
    if not urls or any(expected not in url for url in urls):
        raise RuntimeError(f"dynamic URL patch verification failed: {urls}")
    print(f"dynamic.rsb.smf: patched {len(urls)} lawnstrings URLs -> {expected}...")


def patch_init(src: Path, dst: Path, fonts: dict[str, Path]) -> None:
    raw = ensure_raw_rsb(src.read_bytes())
    replacements_by_group: dict[str, dict[str, bytes]] = {}
    for font_name, font_path in fonts.items():
        hits = find_files_by_basename(raw, font_name)
        if not hits:
            raise FileNotFoundError(f"{font_name} was not found in init.rsb")
        payload = font_path.read_bytes()
        for group, path in hits:
            replacements_by_group.setdefault(group, {})[path] = payload
            print(f"init: replace {group}|{path} ({len(payload)} bytes)")
    rebuilt = raw
    for group, replacements in replacements_by_group.items():
        rebuilt = replace_group_files(rebuilt, group, replacements)
    packed, _groups, _changed = compress_rsb(rebuilt)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(packed)
    after = file_hashes(ensure_raw_rsb(packed))
    for font_name, font_path in fonts.items():
        hits = find_files_by_basename(packed, font_name)
        payload = font_path.read_bytes()
        import hashlib

        digest = hashlib.md5(payload).hexdigest()
        for group, path in hits:
            key = f"{group}|{path}"
            if after.get(key) != digest:
                raise RuntimeError(f"font verify failed for {key}")
    print("init.rsb.smf: fonts replaced and verified")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Patch latest pvz2c-rsb release assets.")
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--work", type=Path, default=Path("work"))
    parser.add_argument("--dynamic", type=Path, help="optional local dynamic.rsb.smf")
    parser.add_argument("--init", type=Path, help="optional local init.rsb.smf")
    parser.add_argument("--tag", help="override release tag, e.g. 4.3.2_1925")
    args = parser.parse_args(argv)

    assets: dict[str, str] = {}
    tag = args.tag
    if args.dynamic is None or args.init is None:
        release = latest_release()
        tag = tag or release["tag_name"]
        for asset in release.get("assets", []):
            assets[asset["name"]] = asset["browser_download_url"]
        print(f"latest release: {tag}")
    elif tag is None:
        raise SystemExit("--tag is required when using local --dynamic/--init files")

    version = version_without_build(tag)
    args.work.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)

    dynamic_src = args.dynamic
    if dynamic_src is None:
        url = assets.get("dynamic.rsb.smf")
        if not url:
            print("dynamic.rsb.smf is not in the latest release, skip")
        else:
            dynamic_src = args.work / "dynamic.rsb.smf"
            print("downloading dynamic.rsb.smf")
            download_asset(url, dynamic_src)
    if dynamic_src is not None:
        patch_dynamic(dynamic_src, args.out / "dynamic.rsb.smf", version)

    init_src = args.init
    if init_src is None:
        url = assets.get("init.rsb.smf")
        if not url:
            print("init.rsb.smf is not in the latest release, skip")
        else:
            init_src = args.work / "init.rsb.smf"
            print("downloading init.rsb.smf")
            download_asset(url, init_src)
    if init_src is not None:
        fonts = decrypt_fonts(args.work / "fonts")
        patch_init(init_src, args.out / "init.rsb.smf", fonts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
