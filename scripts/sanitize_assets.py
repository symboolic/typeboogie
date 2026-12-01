"""Remove workstation paths from PNG metadata and uncompressed Blender files.

Run after exporting assets, before committing them. Blender string slots retain
their original size; geometry, animation, pointers and PNG image data stay intact.
"""

from __future__ import annotations

import argparse
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PERSONAL_PATH = re.compile(rb"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^\x00\r\n]+")


def clean_png(data: bytes) -> bytes:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Not a PNG")
    out = bytearray(data[:8])
    offset = 8
    while offset < len(data):
        size = struct.unpack_from(">I", data, offset)[0]
        end = offset + size + 12
        if end > len(data):
            raise ValueError("Truncated PNG chunk")
        kind = data[offset + 4 : offset + 8]
        # Exporter comments can contain filesystem paths; keep all image chunks.
        if kind not in (b"tEXt", b"iTXt", b"zTXt", b"eXIf"):
            out.extend(data[offset:end])
        offset = end
    return bytes(out)


def clean_blend(data: bytes) -> bytes:
    if not data.startswith(b"BLENDER"):
        raise ValueError(
            "Expected an uncompressed .blend file; save uncompressed first"
        )

    def relative(match):
        path = match.group().replace(b"\\", b"/")
        # Blender also stores the home directory itself in file-browser state.
        # Its last component is an account name, not an asset filename.
        components = path.strip(b"/").split(b"/")
        home_parts = 3 if b":" in components[0] else 2
        replacement = b"" if len(components) <= home_parts else b"//" + components[-1]
        if len(replacement) > len(path):
            raise ValueError("Replacement does not fit in Blender string slot")
        return replacement.ljust(len(path), b"\x00")

    return PERSONAL_PATH.sub(relative, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Fail if files need sanitizing"
    )
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()
    paths = args.paths or [
        ROOT / "assets",
        ROOT / "desktop/ui",
    ]
    changed = []
    for root in paths:
        files = root.rglob("*") if root.is_dir() else [root]
        for path in files:
            if path.suffix not in (".png", ".blend"):
                continue
            data = path.read_bytes()
            cleaned = clean_blend(data) if path.suffix == ".blend" else clean_png(data)
            if data != cleaned:
                changed.append(path)
                if not args.check:
                    path.write_bytes(cleaned)
                print(
                    path.relative_to(ROOT) if path.is_relative_to(ROOT) else path.name
                )
    if args.check and changed:
        raise SystemExit("Asset metadata needs sanitizing")


if __name__ == "__main__":
    main()
