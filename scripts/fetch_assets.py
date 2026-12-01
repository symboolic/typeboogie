"""Scarica dalla CDN gli asset distribuiti con Typeboogie (font, logo, icone, soundfont, mascotte) e ne verifica gli SHA-256.
Idempotente: i file già presenti e integri non si riscaricano. Funziona su macOS, Windows e in CI."""

import hashlib
import json
import os
import runpy
import sys
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
lock = json.load(open("desktop/assets.lock.json", encoding="utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str, path: str, want: str) -> bytes:
    if urlsplit(url).scheme != "https":
        raise ValueError("Asset downloads require HTTPS")
    if os.path.exists(path):
        data = open(path, "rb").read()
        if sha(data) == want:
            return data
    with urllib.request.urlopen(url, timeout=120) as response:
        if urlsplit(response.geturl()).scheme != "https":
            raise ValueError("Asset download redirected away from HTTPS")
        data = response.read(256 * 1024 * 1024 + 1)
    if len(data) > 256 * 1024 * 1024 or sha(data) != want:
        sys.exit(f"asset: checksum errato per {url}")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    print("  scaricato", os.path.relpath(path, ROOT), f"{len(data) // 1024} KB")
    return data


# font, logo e icone: manifest versionato, ogni file nella sua cartella del repo
app = lock["app"]
base = lock["base"] + app["path"]
manifest = json.loads(
    fetch(
        base + "manifest.json",
        os.path.join("build", "assets-manifest.json"),
        app["manifest_sha256"],
    )
)
count = 0
for name, digest in manifest["files"].items():
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name or ":" in name:
        raise ValueError("Invalid asset manifest path")
    for prefix, target in app["targets"].items():
        if name.startswith(prefix):
            path = Path(target) / name[len(prefix) :]
            if not path.resolve().is_relative_to(Path(target).resolve()):
                raise ValueError("Asset path escapes its destination")
            fetch(base + name, str(path), digest)
            count += 1
            break
print(f"asset {app['id']}: {count} file verificati")

# soundfont GeneralUser GS
sf = lock["soundfont"]
fetch(lock["base"] + sf["path"], sf["target"], sf["sha256"])
print("soundfont verificato")

# mascotte (lock e logica propri)
runpy.run_path(os.path.join(ROOT, "scripts", "fetch_mascot.py"), run_name="__main__")
