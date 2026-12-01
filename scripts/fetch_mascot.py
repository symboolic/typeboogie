"""Prepare the pinned mascot bundle for either platform's build."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
MAX_FILE_BYTES = 256 * 1024 * 1024


def asset_path(destination: Path, name: str) -> Path:
    """Manifest paths must stay inside the asset folder on Windows and POSIX."""
    if (
        not isinstance(name, str)
        or not name
        or "\\" in name
        or ":" in name
        or any(ord(c) < 32 for c in name)
    ):
        raise ValueError("Invalid mascot asset path")
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != name:
        raise ValueError("Invalid mascot asset path")
    target = destination.joinpath(*relative.parts)
    if not target.resolve().is_relative_to(destination.resolve()):
        raise ValueError("Mascot asset path escapes its destination")
    return target


def fetch_bundle(lock: dict, destination: Path):
    base = lock["base"]
    parsed = urlsplit(base)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not base.endswith("/")
    ):
        raise ValueError("Mascot base must be an HTTPS directory URL")
    destination.mkdir(parents=True, exist_ok=True)

    def get(name, digest, limit=MAX_FILE_BYTES):
        target = asset_path(destination, name)
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ValueError("Invalid mascot SHA-256")
        if target.is_file():
            data = target.read_bytes()
            if hashlib.sha256(data).hexdigest() == digest:
                return data
        with urllib.request.urlopen(base + name, timeout=30) as response:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Mascot download redirected away from HTTPS")
            data = response.read(limit + 1)
        if len(data) > limit or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Mascot download size/checksum mismatch: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"Downloaded {name} ({len(data) // 1024} KB)", flush=True)
        return data

    manifest = json.loads(get(lock["manifest"], lock["manifest_sha256"], 1024 * 1024))
    files = [(a["sheet"], a["sha256"]) for a in manifest["anims"].values()]
    transitions = manifest.get("transitions") or {}
    for clips in (transitions.get("out") or {}).values():
        files.extend(
            ("transitions/" + clip["sheet"], clip["sha256"])
            for clip in clips
            if clip.get("frames") and clip.get("sheet")
        )
    files.extend(
        ("transitions/" + clip["sheet"], clip["sha256"])
        for clip in (transitions.get("in") or {}).values()
        if clip.get("frames") and clip.get("sheet")
    )
    for variant in (manifest.get("variants") or {}).values():
        files.extend(
            (variant["path"] + name, digest)
            for name, digest in variant["sha256"].items()
        )
    sizes = []
    for px in lock.get("sizes", [256]):
        size = (manifest.get("sizes") or {}).get(str(px))
        if px == manifest.get("frame", 256):
            sizes.append(px)
        elif size is not None:
            sizes.append(px)
            files.extend(
                (size["path"] + name, digest) for name, digest in size["sha256"].items()
            )
            for variant in (size.get("variants") or {}).values():
                files.extend(
                    (variant["path"] + name, digest)
                    for name, digest in variant["sha256"].items()
                )
    for name, digest in files:
        get(name, digest)
    asset_path(destination, "sizes.json").write_text(json.dumps(sizes))
    keep = {lock["manifest"], "sizes.json", *(name for name, _ in files)}
    for path in destination.rglob("*"):
        if path.is_file() and path.relative_to(destination).as_posix() not in keep:
            path.unlink()
    print(f"Mascot {lock['id']}: {len(files)} sheets verified", flush=True)


if __name__ == "__main__":
    fetch_bundle(
        json.loads((ROOT / "desktop/mascot.lock.json").read_text()),
        ROOT / "desktop/ui/mascot",
    )
