"""Patch LawnStringServerConfig URLs inside SERVERCONFIG.RTON."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from .rton_crypt import decrypt_rton, encrypt_rton, json_to_rton, rton_to_json

LAWNSTRING_BASE = "https://pvsz2c.github.io/pvz2c-localization"


def version_without_build(tag: str) -> str:
    return tag.split("_", 1)[0]


def rewrite_lawnstring_url(url: str, version: str) -> str:
    path = urlsplit(url).path or ""
    marker = None
    for candidate in ("/ad/", "/ios/"):
        idx = path.lower().find(candidate)
        if idx != -1:
            marker = path[idx:]
            break
    if marker is None:
        raise ValueError(f"lawnstrings URL has no /ad/ or /ios/ suffix: {url}")
    return f"{LAWNSTRING_BASE}/{version}/ru{marker}"


def patch_serverconfig_rton(blob: bytes, version: str) -> bytes:
    payload = json.loads(rton_to_json(decrypt_rton(blob)).decode("utf-8"))
    changed = 0
    for obj in payload.get("objects", []):
        if obj.get("objclass") != "LawnStringServerConfig":
            continue
        data = obj.setdefault("objdata", {})
        for key, value in list(data.items()):
            if isinstance(value, str) and ("://" in value):
                data[key] = rewrite_lawnstring_url(value, version)
                changed += 1
    if changed == 0:
        raise ValueError("LawnStringServerConfig URLs were not found")
    encoded = json.dumps(payload, ensure_ascii=False, indent=4).encode("utf-8")
    return encrypt_rton(json_to_rton(encoded))
