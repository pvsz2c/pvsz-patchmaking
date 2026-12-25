"""Replace sprites inside PvZ2C texture atlases (PTX format 161 = ASTC 5x5, 162 = ASTC 6x6).

Layout of the patch folder (one sub-folder per RSB):

    textures/<rsb name>/<SPRITE_ID>.png      e.g. textures/uicommon/IMAGE_..._1000X332.png

Each PNG must have exactly the sprite size (aw x ah from RESOURCES<RSB>.RTON).
The atlas is decoded, the sprite is pasted at (ax, ay), and only the ASTC
blocks covered by the sprite are re-encoded with astcenc and spliced into the
original texture: the rest of the atlas stays bit-exact.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image

from .rsb import _decode_group, _walk_name_tree_meta, list_groups, u32
from .rsg_files import ensure_raw_rsb, replace_group_files
from .rton_crypt import decrypt_rton, rton_to_json

ASTC_MAGIC = 0x5CA1AB13
FMT_ASTC_5X5 = 161
FMT_ASTC_6X6 = 162
BLOCK = 5
BLOCKS = {FMT_ASTC_5X5: 5, FMT_ASTC_6X6: 6}


def astcenc_path() -> str:
    exe = os.environ.get("ASTCENC")
    if exe:
        return exe
    for name in ("astcenc-avx2", "astcenc-sse4.1", "astcenc-sse2", "astcenc"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("astcenc not found (set ASTCENC=path)")


def _astc_header(w: int, h: int, block: int = BLOCK) -> bytes:
    return (
        struct.pack("<I", ASTC_MAGIC)
        + bytes([block, block, 1])
        + w.to_bytes(3, "little")
        + h.to_bytes(3, "little")
        + (1).to_bytes(3, "little")
    )


def blocks_size(w: int, h: int, block: int = BLOCK) -> int:
    return -(-w // block) * -(-h // block) * 16


def _run(cmd: list[str], tries: int = 3) -> None:
    """astcenc with retries: temp files on a network drive fail now and then."""
    for i in range(tries):
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode == 0:
            return
        if i == tries - 1:
            raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
        time.sleep(2)


def astc_decode(raw: bytes, w: int, h: int, exe: str | None = None, block: int = BLOCK) -> Image.Image:
    exe = exe or astcenc_path()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src, dst = Path(tmp, "in.astc"), Path(tmp, "out.png")
        src.write_bytes(_astc_header(w, h, block) + raw[: blocks_size(w, h, block)])
        _run([exe, "-dl", str(src), str(dst)])
        with Image.open(dst) as im:
            return im.convert("RGBA")


def astc_encode(im: Image.Image, exe: str | None = None, quality: str = "-thorough", block: int = BLOCK) -> bytes:
    exe = exe or astcenc_path()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src, dst = Path(tmp, "in.png"), Path(tmp, "out.astc")
        im.convert("RGBA").save(src)
        _run([exe, "-cl", str(src), str(dst), f"{block}x{block}", quality, "-silent"])
        data = dst.read_bytes()
    if struct.unpack_from("<I", data, 0)[0] != ASTC_MAGIC:
        raise ValueError("astcenc output is not .astc")
    return data[16:]


def _resources(raw: bytes) -> dict:
    for group in list_groups(raw):
        if not group.name.upper().startswith("__MANIFESTGROUP__"):
            continue
        p0, _p1, _off, _flags = _decode_group(raw, group)
        tree = group.rsg_off + u32(raw, group.rsg_off + 0x4C)
        for name, _kind, off, size, _meta in _walk_name_tree_meta(raw, tree):
            if name.upper().endswith(".RTON"):
                blob = p0.data[off : off + size]
                rton = blob if blob[:4] == b"RTON" else decrypt_rton(blob)
                return json.loads(rton_to_json(rton))
    raise FileNotFoundError("no __MANIFESTGROUP__ resources in this RSB")


def sprite_index(raw: bytes) -> dict[str, dict]:
    """SPRITE_ID -> {atlas: 'ATLASES\\X.PTX', ax, ay, aw, ah}."""
    res = _resources(raw)
    atlases: dict[str, str] = {}
    for g in res.get("groups", []):
        for r in g.get("resources") or []:
            if r.get("type") == "Image" and r.get("atlas"):
                path = r["path"] if isinstance(r["path"], str) else "\\".join(r["path"])
                atlases[r["id"]] = path.replace("/", "\\").upper() + ".PTX"
    out: dict[str, dict] = {}
    for g in res.get("groups", []):
        for r in g.get("resources") or []:
            if r.get("type") == "Image" and not r.get("atlas") and r.get("parent") in atlases and r.get("aw"):
                out[r["id"]] = {"atlas": atlases[r["parent"]], **{k: int(r[k]) for k in ("ax", "ay", "aw", "ah")}}
    return out


def _textures(raw: bytes) -> dict[str, dict]:
    """'ATLASES\\X.PTX' -> {group, name, w, h, fmt, pos, size}: pos — absolute offset of the PTX data in a raw RSB.

    No data is copied here: an RSB holds hundreds of MB of atlases, read only the ones you patch (tex_data).
    """
    ptx_begin, ptx_size = u32(raw, 0x58), u32(raw, 0x5C)
    each = u32(raw, 0x30)
    out: dict[str, dict] = {}
    for group in list_groups(raw):
        ptx_before = u32(raw, group.info_off + each - 4)
        ro = group.rsg_off
        tree = ro + u32(raw, ro + 0x4C)
        items = [it for it in _walk_name_tree_meta(raw, tree) if it[1] == 1]
        if not items:
            continue
        p1_off, p1_stored, p1_full = u32(raw, ro + 0x28), u32(raw, ro + 0x2C), u32(raw, ro + 0x30)
        if p1_stored != p1_full:
            raise ValueError(f"{group.name}: GPU part is compressed, expected a raw RSB")
        for name, _kind, off, size, meta in items:
            pi = ptx_begin + (ptx_before + u32(raw, meta + 12)) * ptx_size
            w, h, _pitch, fmt = struct.unpack_from("<4I", raw, pi)
            out[name.upper()] = {"group": group.name, "name": name, "w": w, "h": h, "fmt": fmt,
                                 "pos": ro + p1_off + off, "size": size}
    return out


def tex_data(raw, tex: dict) -> bytes:
    return bytes(raw[tex["pos"] : tex["pos"] + tex["size"]])


def splice_region(data: bytes, tex_w: int, region_blocks: bytes, bx: int, by: int, bw: int, bh: int,
                  block: int = BLOCK) -> bytes:
    per_row = -(-tex_w // block)
    out = bytearray(data)
    for j in range(bh):
        dst = ((by + j) * per_row + bx) * 16
        out[dst : dst + bw * 16] = region_blocks[j * bw * 16 : (j + 1) * bw * 16]
    return bytes(out)


def patch_atlas(tex: dict, sprites: list[tuple[dict, Image.Image]], exe: str | None = None) -> bytes:
    BLOCK = BLOCKS.get(tex["fmt"])
    if BLOCK is None:
        raise ValueError(f"{tex['name']}: PTX format {tex['fmt']} is not ASTC 5x5/6x6")
    w, h = tex["w"], tex["h"]
    atlas = astc_decode(tex["data"], w, h, exe, BLOCK)
    data = tex["data"]
    for rect, img in sprites:
        atlas.paste(img, (rect["ax"], rect["ay"]))
        bx, by = rect["ax"] // BLOCK, rect["ay"] // BLOCK
        bx1, by1 = -(-(rect["ax"] + rect["aw"]) // BLOCK), -(-(rect["ay"] + rect["ah"]) // BLOCK)
        bw, bh = bx1 - bx, by1 - by
        region = Image.new("RGBA", (bw * BLOCK, bh * BLOCK))
        crop = atlas.crop((bx * BLOCK, by * BLOCK, min(w, bx1 * BLOCK), min(h, by1 * BLOCK)))
        region.paste(crop, (0, 0))
        # pixels past the texture edge: repeat the last row/column
        if crop.width < region.width:
            col = crop.crop((crop.width - 1, 0, crop.width, crop.height))
            for x in range(crop.width, region.width):
                region.paste(col, (x, 0))
        if crop.height < region.height:
            row = region.crop((0, crop.height - 1, region.width, crop.height))
            for y in range(crop.height, region.height):
                region.paste(row, (0, y))
        data = splice_region(data, w, astc_encode(region, exe, block=BLOCK), bx, by, bw, bh, BLOCK)
    return data


def load_sprite_folder(folder: Path) -> dict[str, Image.Image]:
    out = {}
    for p in sorted(Path(folder).glob("*.png")):
        with Image.open(p) as im:
            out[p.stem.upper()] = im.convert("RGBA")
    return out


def apply_textures(data: bytes, sprites: dict[str, Image.Image], exe: str | None = None, log=print) -> bytearray:
    """Return a raw (uncompressed) RSB with the sprites replaced.

    A patched atlas keeps its byte size (same ASTC grid), so it is written over the old one in place:
    one copy of the RSB in memory, no group rebuild, AutoPool sizes stay valid.
    """
    raw = ensure_raw_rsb(data)
    raw = raw if isinstance(raw, bytearray) else bytearray(raw)
    index = {k.upper(): v for k, v in sprite_index(raw).items()}
    textures = _textures(raw)
    by_atlas: dict[str, list[tuple[dict, Image.Image]]] = {}
    for sid, img in sprites.items():
        rect = index.get(sid.upper())
        if rect is None:
            raise KeyError(f"sprite {sid} is not in this RSB")
        if img.size != (rect["aw"], rect["ah"]):
            raise ValueError(f"{sid}: PNG {img.size[0]}x{img.size[1]}, sprite {rect['aw']}x{rect['ah']}")
        by_atlas.setdefault(rect["atlas"], []).append((rect, img))
    for atlas, items in by_atlas.items():
        tex = dict(textures[atlas])
        tex["data"] = tex_data(raw, tex)
        new = patch_atlas(tex, items, exe)
        if len(new) != tex["size"]:
            raise RuntimeError(f"{atlas}: size changed")
        raw[tex["pos"] : tex["pos"] + tex["size"]] = new
        log(f"textures: {tex['group']}|{tex['name']}: {len(items)} sprite(s)")
    return raw
