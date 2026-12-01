"""Archivio del «sorgente corrispondente» (GPLv3 §6) di una release di Typeboogie (macOS e Windows).

Crea dist/Typeboogie-<versione>-source.tar.gz con:
  typeboogie/            il nostro codice al commit della build (git archive HEAD)
  third_party/python/    gli sdist delle dipendenze Python incluse nell'app su macOS e Windows (versioni e SHA-256
                         da uv.lock) e di PyInstaller (il suo bootloader è nel motore)
  third_party/native/    FluidSynth (desktop/assets.lock.json) e CPython delle versioni usate dalle build
                         (SOURCE_PYTHON_VERSIONS, altrimenti quella dell'interprete in uso)
  third_party/windows/   sorgenti delle DLL native del pacchetto Windows (SDL3, libsndfile e codec;
                         desktop/assets.lock.json «windows_native»)
  third_party/rust/      `cargo vendor --locked` delle dipendenze della shell Tauri
  SOURCES.md             componenti, licenze, provenienza, SHA-256 e istruzioni per ricompilare

Ogni download è verificato: SHA-256 da uv.lock / assets.lock.json, o dal registro (PyPI, python.org) via HTTPS.
Va eseguito con l'interprete della build: `uv run python scripts/source_bundle.py`.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

if sys.version_info < (3, 11):
    sys.exit("source_bundle: serve Python 3.11+ (usa `uv run python scripts/source_bundle.py`)")
import tomllib  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build" / "source-cache"
MAX_DOWNLOAD = 512 * 1024 * 1024

# licenze note delle dipendenze runtime (per SOURCES.md; i testi completi sono negli sdist)
LICENSES = {
    "linkpython-extern": "Unlicense (wrapper) + GPL-2.0-or-later (Ableton Link, incluso nello sdist)",
    "numpy": "BSD-3-Clause (e componenti inclusi, vedi lo sdist)",
    "pyfluidsynth": "LGPL-2.1 (testo e intestazioni del sorgente; i metadati PyPI dicono MIT per errore)",
    "pynput": "LGPL-3.0",
    "pyobjc-core": "MIT",
    "pyobjc-framework-applicationservices": "MIT",
    "pyobjc-framework-cocoa": "MIT",
    "pyobjc-framework-coretext": "MIT",
    "pyobjc-framework-quartz": "MIT",
    "six": "MIT",
    "pyinstaller": "GPL-2.0-or-later con eccezione per il bootloader",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, dest: Path, sha256: str | None = None, md5: str | None = None) -> str:
    """Scarica (o riusa dalla cache) e verifica. Ritorna lo SHA-256 del file."""
    if urlsplit(url).scheme != "https":
        raise SystemExit(f"source_bundle: URL non HTTPS: {url}")
    cached = CACHE / dest.name
    if not (cached.exists() and (sha256 is None or sha256_file(cached) == sha256)):
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(cached.suffix + ".part")
        with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as out:
            if urlsplit(r.geturl()).scheme != "https":
                raise SystemExit(f"source_bundle: redirect non HTTPS per {url}")
            size = 0
            for block in iter(lambda: r.read(1 << 20), b""):
                size += len(block)
                if size > MAX_DOWNLOAD:
                    raise SystemExit(f"source_bundle: download troppo grande: {url}")
                out.write(block)
        tmp.replace(cached)
    got = sha256_file(cached)
    if sha256 is not None and got != sha256:
        raise SystemExit(f"source_bundle: SHA-256 errato per {url}")
    if md5 is not None and hashlib.md5(cached.read_bytes()).hexdigest() != md5:  # noqa: S324 (verifica, non sicurezza)
        raise SystemExit(f"source_bundle: MD5 errato per {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cached, dest)
    return got


def json_get(url: str):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)


def runtime_packages() -> list[tuple[str, str]]:
    """Dipendenze runtime per macOS e Windows (quelle che PyInstaller mette nel motore), più PyInstaller."""
    out = subprocess.run(
        ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout
    from packaging.markers import Marker  # disponibile nell'ambiente di build (dipendenza di PyInstaller)

    envs = [{"sys_platform": "darwin", "platform_system": "Darwin", "os_name": "posix"},
            {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt"}]
    pkgs = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        spec, _, marker = line.partition(";")
        name, _, version = spec.strip().partition("==")
        if marker.strip() and not any(Marker(marker.strip()).evaluate(env) for env in envs):
            continue
        pkgs.append((name.strip(), version.strip()))
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    pyi = next(p for p in lock["package"] if p["name"] == "pyinstaller")
    pkgs.append(("pyinstaller", pyi["version"]))
    return sorted(set(pkgs))


def python_sdists(dest: Path) -> list[dict]:
    lock = {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]}
    rows = []
    for name, version in runtime_packages():
        entry = lock.get(name)
        if entry is None or entry["version"] != version:
            raise SystemExit(f"source_bundle: {name}=={version} non trovato in uv.lock")
        sdist = entry.get("sdist")
        if sdist:
            url, sha = sdist["url"], sdist["hash"].removeprefix("sha256:")
            origin = "uv.lock"
        else:
            info = json_get(f"https://pypi.org/pypi/{name}/{version}/json")
            files = [u for u in info["urls"] if u["packagetype"] == "sdist"]
            if not files:
                raise SystemExit(f"source_bundle: nessuno sdist su PyPI per {name}=={version}")
            url, sha = files[0]["url"], files[0]["digests"]["sha256"]
            origin = "PyPI"
        fname = url.rsplit("/", 1)[1]
        got = download(url, dest / fname, sha256=sha)
        rows.append({"name": name, "version": version, "license": LICENSES.get(name, "vedi lo sdist"),
                     "url": url, "sha256": got, "file": f"third_party/python/{fname}", "origin": origin})
        print(f"  {name} {version}: {fname}")
    return rows


def native_sources(dest: Path) -> list[dict]:
    rows = []
    fs = json.loads((ROOT / "desktop/assets.lock.json").read_text(encoding="utf-8"))["fluidsynth"]
    fname = f"fluidsynth-{fs['version']}.tar.gz"
    got = download(fs["url"], dest / fname, sha256=fs["sha256"])
    rows.append({"name": "FluidSynth", "version": fs["version"], "license": "LGPL-2.1-or-later", "url": fs["url"],
                 "sha256": got, "file": f"third_party/native/{fname}", "origin": "desktop/assets.lock.json"})
    print(f"  FluidSynth {fs['version']}")

    versions = os.environ.get("SOURCE_PYTHON_VERSIONS") or platform.python_version()
    for pyver in sorted({v.strip() for v in versions.split(",") if v.strip()}):
        if not re.fullmatch(r"\d+\.\d+\.\d+", pyver):
            raise SystemExit(f"source_bundle: versione di Python inattesa {pyver}")
        rows += cpython_source(dest, pyver)
    return rows


def cpython_source(dest: Path, pyver: str) -> list[dict]:
    rows = []
    url = f"https://www.python.org/ftp/python/{pyver}/Python-{pyver}.tar.xz"
    md5 = None
    try:  # python.org pubblica MD5 (e il bundle sigstore) per ogni file della release
        rel = json_get(f"https://www.python.org/api/v2/downloads/release/?name=Python%20{pyver}")
        rid = rel[0]["resource_uri"].rstrip("/").rsplit("/", 1)[1]
        for f in json_get(f"https://www.python.org/api/v2/downloads/release_file/?release={rid}"):
            if f["url"] == url:
                md5 = f.get("md5_sum") or None
    except Exception as ex:  # noqa: BLE001
        print(f"  (python.org API non disponibile: {ex}; SHA-256 calcolato e registrato)")
    got = download(url, dest / f"Python-{pyver}.tar.xz", md5=md5)
    sig = download(url + ".sigstore", dest / f"Python-{pyver}.tar.xz.sigstore")
    rows.append({"name": "CPython", "version": pyver, "license": "PSF-2.0", "url": url, "sha256": got,
                 "file": f"third_party/native/Python-{pyver}.tar.xz",
                 "origin": "python.org" + (" (MD5 della release verificato)" if md5 else "")})
    rows.append({"name": "CPython (firma sigstore)", "version": pyver, "license": "—", "url": url + ".sigstore",
                 "sha256": sig, "file": f"third_party/native/Python-{pyver}.tar.xz.sigstore", "origin": "python.org"})
    print(f"  CPython {pyver}")
    return rows


def windows_sources(dest: Path) -> list[dict]:
    """Sorgenti delle DLL native incluse nel pacchetto Windows (versioni e SHA-256 da assets.lock.json)."""
    win = json.loads((ROOT / "desktop/assets.lock.json").read_text(encoding="utf-8"))["windows_native"]
    rows = []
    for src in win["sources"]:
        fname = src["url"].rsplit("/", 1)[1]
        got = download(src["url"], dest / fname, sha256=src["sha256"])
        note = " — versione dedotta, vedi sotto" if src.get("inferred") else ""
        rows.append({"name": f"{src['name']} ({src['dll']})", "version": src["version"] + note,
                     "license": src["license"], "url": src["url"], "sha256": got,
                     "file": f"third_party/windows/{fname}", "origin": "desktop/assets.lock.json"})
        print(f"  {src['name']} {src['version']}")
    return rows


def rust_vendor(dest: Path) -> dict:
    vendor = dest / "vendor"
    cfg = subprocess.run(
        ["cargo", "vendor", "--locked", "--versioned-dirs", "--manifest-path",
         str(ROOT / "desktop/src-tauri/Cargo.toml"), str(vendor)],
        check=True, capture_output=True, text=True,
    ).stdout
    cfg = cfg.replace(str(vendor), "../../third_party/rust/vendor")
    (dest / "cargo-config.toml").write_text(cfg, encoding="utf-8")
    crates = sorted(p.name for p in vendor.iterdir() if p.is_dir())
    print(f"  Rust: {len(crates)} crate")
    return {"crates": len(crates)}


def write_sources_md(path: Path, version: str, commit: str, rows: list[dict], rust: dict):
    lines = [
        f"# Typeboogie {version} — sorgente corrispondente",
        "",
        f"Questo archivio accompagna le release macOS e Windows di Typeboogie {version} (commit `{commit}`) e contiene",
        "il sorgente completo per ricompilarla, come richiesto dalla GPL-3.0-or-later sotto cui l'app è distribuita",
        "(include Ableton Link, GPL-2.0-or-later). Le componenti LGPL (FluidSynth, pyfluidsynth, pynput) si possono",
        "sostituire ricompilando l'app da questo archivio.",
        "",
        "## Contenuto",
        "",
        "- `typeboogie/` — il codice di Typeboogie al commit della release (MIT; vedi `typeboogie/THIRD_PARTY_NOTICES.md`).",
        "- `third_party/python/` — gli sdist delle dipendenze Python incluse nel motore, e di PyInstaller.",
        "- `third_party/native/` — sorgenti di FluidSynth e di CPython (l'app usa una build python-build-standalone",
        "  della stessa versione, https://github.com/astral-sh/python-build-standalone).",
        "- `third_party/windows/` — sorgenti delle DLL native del pacchetto Windows: SDL3, libsndfile e i codec che",
        "  libsndfile include staticamente (FLAC, Opus, libvorbis, libogg, LAME, mpg123).",
        f"- `third_party/rust/vendor/` — `cargo vendor --locked` delle {rust['crates']} crate della shell Tauri",
        "  (`third_party/rust/cargo-config.toml` le rende la sorgente delle dipendenze).",
        "",
        "Font, logo, icone, mascotte e il banco di suoni GeneralUser GS sono dati, non codice: li scaricano gli script",
        "dalla CDN di Symboolic, verificati con gli SHA-256 di `desktop/assets.lock.json` e `desktop/mascot.lock.json`.",
        "",
        "## Componenti",
        "",
        "| Componente | Versione | Licenza | File | SHA-256 | Provenienza |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(f"| {r['name']} | {r['version']} | {r['license']} | `{r['file']}` | `{r['sha256']}` | "
                     f"[{r['origin']}]({r['url']}) |")
    lines += [
        "",
        "## Ricompilare l'app per macOS (Apple Silicon, macOS 14+)",
        "",
        "Servono Xcode Command Line Tools, Homebrew (`brew install cmake ninja`), Rust stable, `uv` e la CLI di Tauri",
        "(`cargo install tauri-cli --version '=2.10.1' --locked`).",
        "",
        "```sh",
        "cd typeboogie",
        "# dipendenze Python: le versioni esatte di uv.lock (gli sdist corrispondenti sono in ../third_party/python,",
        "# verificabili con gli SHA-256 qui sopra; per compilarle dal sorgente: uv sync --frozen --no-binary)",
        "uv sync --frozen",
        "# dipendenze Rust dal vendor di questo archivio",
        "mkdir -p desktop/src-tauri/.cargo && sed 's#../../third_party#'\"$PWD\"'/../third_party#' \\",
        "  ../third_party/rust/cargo-config.toml > desktop/src-tauri/.cargo/config.toml",
        "# FluidSynth dal sorgente di questo archivio (setup_assets.sh lo riusa se lo SHA-256 coincide con assets.lock.json)",
        "mkdir -p build/assets/build-src && cp ../third_party/native/fluidsynth-*.tar.gz build/assets/build-src/fs.tar.gz",
        "./scripts/setup_assets.sh            # asset dalla CDN + compilazione di FluidSynth",
        "mkdir -p build && KEYPIANO_SIGN_ID=- ./scripts/build_dist.sh   # → dist/Typeboogie.app",
        "```",
        "",
        "La firma Developer ID e la notarizzazione Apple non servono per ricompilare e usare l'app: `KEYPIANO_SIGN_ID=-`",
        "produce una build con firma ad-hoc. Per ricompilare CPython stesso vedi il README del sorgente in",
        "`third_party/native/` e il progetto python-build-standalone.",
        "",
        "## Ricompilare l'app per Windows (x64)",
        "",
        "Servono PowerShell a 64 bit, Rust stable con il target MSVC, `uv` e la CLI di Tauri (stessa versione).",
        "",
        "```powershell",
        "cd typeboogie",
        "./scripts/setup_windows.ps1   # asset dalla CDN + FluidSynth 2.6.2 per Windows (archivio ufficiale verificato)",
        "./scripts/build_windows.ps1   # → dist/Typeboogie-<versione>-windows-x64/…-setup.exe",
        "```",
        "",
        "Le DLL di FluidSynth, SDL3 e libsndfile vengono dall'archivio binario ufficiale di FluidSynth 2.6.2 per Windows",
        "(SHA-256 in `desktop/assets.lock.json`, «windows_native»); i loro sorgenti sono in `third_party/windows/`.",
        "FluidSynth le compila con la pipeline Windows inclusa nel suo sorgente; libsndfile 1.2.2 include staticamente i",
        "codec tramite vcpkg. Le versioni di FLAC, Opus, libvorbis e LAME sono quelle riportate dal binario; mpg123 e",
        "libogg non riportano la versione e sono quelle del port vcpkg in uso al rilascio di libsndfile 1.2.2 (indicate",
        "come «dedotte» nella tabella).",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def make_tar(src: Path, out: Path, mtime: int):
    """tar.gz riproducibile: membri ordinati, proprietario e date fissi."""
    out.parent.mkdir(parents=True, exist_ok=True)
    top = src.name

    def norm(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        ti.mtime = mtime
        ti.mode = (0o755 if (ti.isdir() or ti.mode & 0o111) else 0o644)
        return ti

    with open(out, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=mtime, compresslevel=6) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames.sort()
            rel_dir = Path(dirpath).relative_to(src.parent)
            tar.add(dirpath, arcname=str(rel_dir), recursive=False, filter=norm)
            for fn in sorted(filenames):
                full = Path(dirpath) / fn
                tar.add(full, arcname=str(rel_dir / fn), recursive=False, filter=norm)
    return top


def main():
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "keypiano/__init__.py").read_text()).group(1)
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("source_bundle: versione non valida")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    mtime = int(subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=ROOT, check=True,
                               capture_output=True, text=True).stdout.strip())
    name = f"Typeboogie-{version}-source"
    out = ROOT / "dist" / f"{name}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / name
        (stage / "typeboogie").mkdir(parents=True)
        print("→ codice di Typeboogie (git archive HEAD)")
        archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=ROOT, check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as t:
            t.extractall(stage / "typeboogie", filter="data")
        print("→ dipendenze Python (sdist)")
        rows = python_sdists(stage / "third_party/python")
        print("→ sorgenti nativi")
        rows += native_sources(stage / "third_party/native")
        print("→ sorgenti delle DLL native per Windows")
        rows += windows_sources(stage / "third_party/windows")
        print("→ dipendenze Rust (cargo vendor)")
        rust = rust_vendor(stage / "third_party/rust")
        write_sources_md(stage / "SOURCES.md", version, commit, rows, rust)
        print(f"→ {out.relative_to(ROOT)}")
        make_tar(stage, out, mtime)
    digest = sha256_file(out)
    (out.parent / f"{out.name}.sha256").write_text(f"{digest}  {out.name}\n")
    print(f"{out.name}: {out.stat().st_size / 1048576:.1f} MB, sha256 {digest}")


if __name__ == "__main__":
    main()
