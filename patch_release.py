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

from pvsz_rsb.compiled_text import (
    decode_compiled_text,
    is_compiled_text,
    is_plain_lawnstrings,
    prepare_lawnstrings_payload,
)
from pvsz_rsb.lawnstrings import is_stock_key, merge_lawnstrings, parse_lawnstrings
from pvsz_rsb.rsb import compress_rsb, file_hashes, list_groups, _decode_group, _walk_name_tree, u32
from pvsz_rsb.rsg_files import ensure_raw_rsb, find_files_by_basename, replace_group_files
from pvsz_rsb.rton_crypt import decrypt_rton, rton_to_json
from pvsz_rsb.serverconfig import patch_serverconfig_rton, version_without_build
from pvsz_rsb.textures import apply_textures, load_sprite_folder

SOURCE_REPO = "Archiver2c/pvz2c-rsb"
LOCALIZATION_REPO = "pvsz2c/pvz2c-localization"
FONT_NAMES = ("FZSEJW.TTF", "FZY4JW.TTF", "FZKATJW.TTF")
GPG = os.environ.get("GPG_BIN", "gpg")
LAWNSTRINGS_PATH = r"PROPERTIES\LAWNSTRINGS.TXT"
TEXTURES_DIR = ROOT / "textures"
# files/<rsb>/<group>/<path inside the group>: whole-file replacements (e.g. the Lua window strings in LuaAct)
FILES_DIR = ROOT / "files"
# RSBs handled by their own steps (init: fonts + its textures in --patch-init)
SPECIAL_RSB = {"dynamic", "init"}


def write_tag(out_file: Path, tag: str | None) -> None:
    """<name>.rsb.tag.smf next to the patch: MD5 of the stock RSB in the APK (tags/<tag>.json).
    libSignatureHook ignores a patch whose tag does not match the installed game."""
    if not tag:
        return
    tags_file = ROOT / "tags" / f"{tag}.json"
    if not tags_file.is_file():
        print(f"no tags/{tag}.json - tag sidecar skipped")
        return
    tags = {k.lower(): v for k, v in json.loads(tags_file.read_text(encoding="utf-8")).items()}
    name = out_file.name[: -len(".rsb.smf")]
    if name.lower() in tags:
        out_file.with_name(name + ".rsb.tag.smf").write_text(tags[name.lower()], encoding="ascii")


def texture_targets() -> list[str]:
    """RSB names that have replacement sprites in textures/<name>/."""
    if not TEXTURES_DIR.is_dir():
        return []
    return sorted(p.name for p in TEXTURES_DIR.iterdir() if p.is_dir() and any(p.glob("*.png")))


def _apply_rsb_textures(raw: bytes, name: str) -> bytes:
    folder = TEXTURES_DIR / name
    sprites = load_sprite_folder(folder) if folder.is_dir() else {}
    if not sprites:
        return raw
    print(f"{name}: replacing {len(sprites)} sprite(s) from textures/{name}")
    return apply_textures(raw, sprites)


def group_replacements(name: str) -> dict[str, dict[str, bytes]]:
    """Replacement files of files/<name>/: {group: {PATH: bytes}}."""
    out: dict[str, dict[str, bytes]] = {}
    base = FILES_DIR / name
    for f in sorted(base.rglob("*")) if base.is_dir() else []:
        if f.is_file():
            group, *rest = f.relative_to(base).parts
            out.setdefault(group, {})["\\".join(rest).upper()] = f.read_bytes()
    return out


def apply_group_files(raw: bytes, name: str) -> bytes:
    for group, files in group_replacements(name).items():
        print(f"{name}: replacing {group}: {', '.join(files)}")
        raw = replace_group_files(raw, group, files)
        for path, data in files.items():
            if _group_file_bytes(raw, group, path) != data:
                raise RuntimeError(f"{name}: {path} replacement verification failed")
    return raw


def patch_textures_only(src: Path, dst: Path, name: str) -> None:
    raw = ensure_raw_rsb(src.read_bytes())
    before = file_hashes(raw)
    rebuilt = apply_group_files(_apply_rsb_textures(raw, name), name)
    packed, _groups, _changed = compress_rsb(rebuilt, level=19)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(packed)
    after = file_hashes(ensure_raw_rsb(packed))
    changed = [k for k, v in after.items() if before.get(k) != v]
    allowed = {path for files in group_replacements(name).values() for path in files}
    foreign = [k for k in changed if not k.upper().endswith(".PTX")
               and k.split("|", 1)[1].replace("/", "\\").upper() not in allowed]
    if len(after) != len(before) or not changed or foreign:
        raise RuntimeError(f"{name}: unexpected changes {changed[:5]}")
    print(f"{name}.rsb.smf: {len(changed)} texture file(s) changed, {len(packed)} bytes")


def _github_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "pvsz-patchmaking"})
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))


def latest_release() -> dict:
    return _github_json(f"https://api.github.com/repos/{SOURCE_REPO}/releases/latest")


def _version_key(name: str) -> tuple[int, ...]:
    parts = []
    for item in name.split("."):
        parts.append(int(item) if item.isdigit() else 0)
    return tuple(parts)


def latest_ru_android_raw() -> tuple[str, bytes]:
    tree = _github_json(
        f"https://api.github.com/repos/{LOCALIZATION_REPO}/git/trees/master?recursive=1"
    )
    candidates: list[str] = []
    for item in tree.get("tree", []):
        path = item.get("path", "")
        parts = path.split("/")
        if len(parts) == 4 and parts[0] == "raw" and parts[2] == "ru" and parts[3] == "android_file.txt":
            candidates.append(parts[1])
    if not candidates:
        raise FileNotFoundError("no raw/<version>/ru/android_file.txt in localization repo")
    version = sorted(candidates, key=_version_key)[-1]
    url = f"https://raw.githubusercontent.com/{LOCALIZATION_REPO}/master/raw/{version}/ru/android_file.txt"
    req = urllib.request.Request(url, headers={"User-Agent": "pvsz-patchmaking"})
    with urllib.request.urlopen(req) as resp:
        data = resp.read()
    print(f"localization raw: {version}/ru/android_file.txt ({len(data)} bytes)")
    return version, data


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


def patch_dynamic(src: Path, dst: Path, version: str, lawnstrings_raw: bytes) -> None:
    raw = ensure_raw_rsb(src.read_bytes())
    blob = _group_file_bytes(raw, "Packages", r"PACKAGES\SERVERCONFIG.RTON")
    patched_blob = patch_serverconfig_rton(blob, version)
    rebuilt = replace_group_files(raw, "Packages", {r"PACKAGES\SERVERCONFIG.RTON": patched_blob})
    if "dynamic" in texture_targets():  # redrawn discount badges (textures/dynamic)
        rebuilt = _apply_rsb_textures(rebuilt, "dynamic")

    current_text = _group_file_bytes(rebuilt, "LawnStrings", LAWNSTRINGS_PATH)
    stock_plain = decode_compiled_text(current_text) if is_compiled_text(current_text) else current_text
    merged_plain, merge_stats = merge_lawnstrings(stock_plain, lawnstrings_raw)
    packed_text = prepare_lawnstrings_payload(merged_plain, current_text)
    rebuilt = replace_group_files(rebuilt, "LawnStrings", {LAWNSTRINGS_PATH: packed_text})
    print(
        "dynamic.rsb.smf: merged lawnstrings "
        f"replaced={merge_stats['replaced']} added={merge_stats['added']} "
        f"dropped_invalid_keys={merge_stats['dropped_invalid_keys']}"
    )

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
    stored = _group_file_bytes(packed, "LawnStrings", LAWNSTRINGS_PATH)
    if stored != packed_text:
        raise RuntimeError("LawnStrings replacement verification failed")
    stored_plain = decode_compiled_text(stored) if is_compiled_text(stored) else stored
    stored_items = parse_lawnstrings(stored_plain)
    stored_keys = {key for key, _value in stored_items}
    bad_keys = [key for key, _value in stored_items if not is_stock_key(key)]
    if bad_keys:
        raise RuntimeError(f"LawnStrings still has non-ASCII keys: {bad_keys[:5]}")
    missing_required = [key for key in ("PEAVINE", "ELECTRICPEASHOOTER_TOOLTIP") if key not in stored_keys]
    if missing_required:
        raise RuntimeError(f"LawnStrings lost required keys: {missing_required}")
    kind = "plain UTF-8" if is_plain_lawnstrings(stored) else "popcap-compiled-text"
    print(f"dynamic.rsb.smf: patched {len(urls)} lawnstrings URLs -> {expected}...")
    print(f"dynamic.rsb.smf: replaced {LAWNSTRINGS_PATH} ({len(stored)} bytes, {kind})")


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
    rebuilt = _apply_rsb_textures(rebuilt, "init")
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
    parser.add_argument("--patch-dynamic", action="store_true", help="patch dynamic.rsb.smf")
    parser.add_argument("--patch-init", action="store_true", help="patch init.rsb.smf")
    parser.add_argument("--patch-textures", action="store_true",
                        help="patch every other RSB that has sprites in textures/<name>/")
    parser.add_argument("--local", type=Path, action="append", default=[],
                        help="local source RSB for --patch-textures, e.g. --local uicommon.rsb.smf")
    args = parser.parse_args(argv)

    patch_dynamic_file = args.patch_dynamic
    patch_init_file = args.patch_init
    patch_tex = args.patch_textures
    if not patch_dynamic_file and not patch_init_file and not patch_tex:
        patch_dynamic_file = True
        patch_init_file = True
    tex_names = [n for n in texture_targets() if n not in SPECIAL_RSB] if patch_tex else []
    local = {p.name.split(".")[0].lower(): p for p in args.local}

    assets: dict[str, str] = {}
    tag = args.tag
    need_release = (patch_dynamic_file and args.dynamic is None) or (patch_init_file and args.init is None) \
        or any(n.lower() not in local for n in tex_names)
    if need_release or tag is None:
        release = latest_release()
        tag = tag or release["tag_name"]
        for asset in release.get("assets", []):
            assets[asset["name"]] = asset["browser_download_url"]
        print(f"latest release: {tag}")

    version = version_without_build(tag)
    args.work.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)

    if patch_dynamic_file:
        _loc_version, lawnstrings_raw = latest_ru_android_raw()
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
            patch_dynamic(dynamic_src, args.out / "dynamic.rsb.smf", version, lawnstrings_raw)
            write_tag(args.out / "dynamic.rsb.smf", tag)
    else:
        print("dynamic.rsb.smf skipped by selection")

    if patch_init_file:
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
            write_tag(args.out / "init.rsb.smf", tag)
    else:
        print("init.rsb.smf skipped by selection")

    for name in tex_names:
        src = local.get(name.lower())
        if src is None:
            asset = f"{name}.rsb.smf"
            url = assets.get(asset) or next((u for a, u in assets.items() if a.lower() == asset.lower()), None)
            if not url:
                raise SystemExit(f"{asset} is not in release {tag}")
            src = args.work / asset
            print(f"downloading {asset}")
            download_asset(url, src)
        patch_textures_only(src, args.out / f"{name}.rsb.smf", name)
        write_tag(args.out / f"{name}.rsb.smf", tag)
        if src.parent == args.work:
            src.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
