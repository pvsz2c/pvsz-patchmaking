"""Write tags/<version>_<build>.json from the stock tags inside a game APK (assets/<name>.rsb.tag.smf).

python tags_from_apk.py <game.apk> <version>_<build>     e.g. 4.3.42_1935

The tag is the MD5 of the RSB inside the APK. RSBs from Archiver2c/pvz2c-rsb are repacked, their MD5 differs:
tags cannot be made from them. Every tag is checked against the RSB in the same APK.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3 or not re.fullmatch(r"\d+\.\d+\.\d+_\d+", sys.argv[2]):
        raise SystemExit(__doc__)
    tags: dict[str, str] = {}
    bad: list[str] = []
    with zipfile.ZipFile(sys.argv[1]) as apk:
        for entry in sorted(apk.namelist()):
            m = re.fullmatch(r"assets/(\w+)\.rsb\.smf", entry)
            if not m:
                continue
            tag = apk.read(f"assets/{m[1]}.rsb.tag.smf").decode("ascii").strip()
            md5 = hashlib.md5()
            with apk.open(entry) as fh:
                while chunk := fh.read(1 << 20):
                    md5.update(chunk)
            if md5.hexdigest().upper() != tag:
                bad.append(m[1])
            tags[m[1]] = tag
    if bad or not tags:
        raise SystemExit(f"tags do not match the RSBs: {bad}" if bad else "no RSBs in this APK")
    out = Path(__file__).resolve().parent / "tags" / f"{sys.argv[2]}.json"
    out.write_text(json.dumps(tags, indent=1), encoding="utf-8")
    print(f"{out.name}: {len(tags)} tags, all match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
