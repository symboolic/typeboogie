"""Aggiornamento automatico dalle release GitHub pubbliche di Typeboogie (già KeyPiano).

Richieste sempre anonime: l'app non legge token, GitHub CLI né portachiavi (ascolta la tastiera di tutto il
sistema, quindi non deve avere accesso a credenziali). Una release senza checksum SHA-256 non viene scaricata.
macOS: lo zip (dimensione limitata, solo da host GitHub in https) deve contenere un'app firmata Developer ID da
Symboolic (Team 679YTWB626), notarizzata, con la versione del tag e più recente di quella installata. Lo scambio
lo fa uno script fisso che riceve i percorsi come argomenti e ricontrolla la firma subito prima di sostituire.
"""
from __future__ import annotations

import hashlib
import json
import plistlib
import threading
import zipfile
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__

REPO = os.environ.get("KEYPIANO_REPO", "symboolic/typeboogie")
API = f"https://api.github.com/repos/{REPO}"
WINDOWS_ASSET_RE = re.compile(r"(?:Typeboogie|KeyPiano)-[0-9]+\.[0-9]+\.[0-9]+-windows-x64-setup\.exe")
APP_NAMES = ("Typeboogie.app", "KeyPiano.app")   # nome nuovo, poi quello delle release precedenti al cambio di nome
FROZEN = getattr(sys, "frozen", False)


TEAM_ID = "679YTWB626"
BUNDLE_ID = "com.symboolic.keypiano"
# requisito di firma: catena Apple, certificato Developer ID Application, team Symboolic, identificatore dell'app
REQUIREMENT = (f'identifier "{BUNDLE_ID}" and anchor apple generic'
               ' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
               ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
               f' and certificate leaf[subject.OU] = "{TEAM_ID}"')
MAX_UPDATE_BYTES = 300 * 1024 * 1024        # zip scaricato
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024    # contenuto estratto
MAX_ZIP_ENTRIES = 20000
DOWNLOAD_HOSTS = {"api.github.com", "github.com", "codeload.github.com",
                  "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
_TAG_RE = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
_install_lock = threading.Lock()           # un solo aggiornamento alla volta


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def strict_version(tag: str) -> tuple[int, int, int]:
    """Versione di una release: solo X.Y.Z (con «v» facoltativa)."""
    m = _TAG_RE.fullmatch(tag or "")
    if not m:
        raise UpdateError(f"tag di release non valido: {tag[:40]!r}")
    return int(m[1]), int(m[2]), int(m[3])


class UpdateError(Exception):
    pass


# ------------------------------------------------------------------ GitHub
def check_download_url(url: str):
    """Ogni indirizzo del download (anche dopo un redirect): https e solo host di GitHub."""
    parts = urlsplit(url or "")
    if parts.scheme != "https" or (parts.hostname or "") not in DOWNLOAD_HOSTS:
        raise UpdateError("indirizzo di download non ammesso")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_download_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, accept="application/vnd.github+json"):
    check_download_url(url)
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": f"Typeboogie/{__version__}"}
    req = urllib.request.Request(url, headers=headers)
    resp = urllib.request.build_opener(_SafeRedirect).open(req, timeout=60)
    check_download_url(resp.geturl())
    return resp


@dataclass
class Update:
    version: str
    notes: str
    asset_id: int
    asset_name: str
    size: int
    sha256: str | None

    @property
    def page(self) -> str:
        """Pagina della release (aggiornamento a mano su Windows)."""
        return f"https://github.com/{REPO}/releases/tag/v{self.version}"


def check() -> Update | None:
    """Ritorna l'aggiornamento disponibile, None se si è già all'ultima versione."""
    try:
        rel = json.load(_get(f"{API}/releases/latest"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("nessuna release pubblica trovata") from e
        if e.code in (401, 403):
            raise UpdateError("GitHub non risponde (limite di richieste raggiunto, riprova più tardi)") from e
        raise UpdateError(f"GitHub ha risposto {e.code}") from e
    except urllib.error.URLError as e:
        raise UpdateError(f"rete non raggiungibile ({e.reason})") from e
    tag = rel.get("tag_name", "")
    version = strict_version(tag)
    if version <= parse_version(__version__):
        return None
    v = ".".join(map(str, version))
    names = ({f"{b}-{v}-windows-x64-setup.exe" for b in ("Typeboogie", "KeyPiano")} if sys.platform == "win32"
             else {f"{b}-{v}-macOS-arm64.zip" for b in ("Typeboogie", "KeyPiano")})
    asset = next((a for a in rel.get("assets", []) if a.get("name") in names), None)
    if not asset:
        raise UpdateError(f"la release {v} non contiene il pacchetto per questo sistema")
    digest = asset.get("digest") or ""
    sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise UpdateError("la release non dichiara il checksum SHA-256: aggiornamento non disponibile")
    size = asset.get("size", 0)
    if not isinstance(size, int) or not 0 < size <= MAX_UPDATE_BYTES:
        raise UpdateError("dimensione del pacchetto non valida")
    return Update(v, rel.get("body") or "", int(asset["id"]), asset["name"], size, sha)


def _download(upd: Update, dest: Path, progress=None):
    if not upd.sha256:
        raise UpdateError("la release non dichiara il checksum SHA-256: aggiornamento non installato")
    limit = min(MAX_UPDATE_BYTES, upd.size or MAX_UPDATE_BYTES)
    try:
        resp = _get(f"{API}/releases/assets/{int(upd.asset_id)}", accept="application/octet-stream")
    except urllib.error.HTTPError as e:
        raise UpdateError(f"download rifiutato ({e.code})") from e
    except urllib.error.URLError as e:
        raise UpdateError(f"rete non raggiungibile ({e.reason})") from e
    h = hashlib.sha256()
    done = 0
    with open(dest, "xb") as f:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            done += len(chunk)
            if done > limit:
                raise UpdateError("il pacchetto è più grande del previsto")
            f.write(chunk)
            h.update(chunk)
            if progress and upd.size:
                progress(done / upd.size)
    if h.hexdigest() != upd.sha256:
        raise UpdateError("checksum non corrispondente: download corrotto")


def check_zip(source) -> None:
    """Prima di estrarre: percorsi dentro la cartella, link che non escono, dimensione totale limitata."""
    try:
        with zipfile.ZipFile(source) as z:
            infos = z.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise UpdateError("pacchetto con troppi file")
            if sum(i.file_size for i in infos) > MAX_EXTRACTED_BYTES:
                raise UpdateError("il pacchetto estratto sarebbe troppo grande")
            for info in infos:
                name = info.filename
                parts = Path(name).parts
                if name.startswith(("/", "\\")) or ".." in parts or ":" in name:
                    raise UpdateError("percorso non ammesso nel pacchetto")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:      # link simbolico
                    if info.file_size > 1024 or info.compress_size > 4096:
                        raise UpdateError("link non ammesso nel pacchetto")
                    target = z.read(info).decode("utf-8", "replace")
                    resolved = os.path.normpath(os.path.join(os.path.dirname(name), target))
                    if target.startswith("/") or resolved.startswith(".."):
                        raise UpdateError("link non ammesso nel pacchetto")
    except zipfile.BadZipFile as e:
        raise UpdateError("pacchetto non valido") from e


def _codesign_ok(app: Path) -> bool:
    r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", f"-R={REQUIREMENT}", str(app)],
                       capture_output=True, text=True)
    return r.returncode == 0


def _notarized(app: Path) -> bool:
    r = subprocess.run(["/usr/sbin/spctl", "-a", "-t", "exec", "-vv", str(app)], capture_output=True, text=True)
    return r.returncode == 0 and "source=Notarized Developer ID" in (r.stdout + r.stderr)


def _bundle_info(app: Path) -> dict:
    try:
        with (app / "Contents/Info.plist").open("rb") as f:
            info = plistlib.load(f)
        return info if isinstance(info, dict) else {}
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {}


def current_bundle() -> Path | None:
    if not FROZEN:
        return None
    p = Path(sys.executable).resolve()
    for parent in p.parents:
        if parent.suffix == ".app":
            return parent
    return None


# script fisso: nessun percorso nel sorgente, tutto arriva come argomento
SWAP_SCRIPT = r"""#!/bin/zsh -f
# argomenti: PID APP NUOVA DESTINAZIONE CARTELLA RIAPRI REQUISITO
pid=$1 app=$2 new=$3 dest=$4 work=$5 relaunch=$6 req=$7
for i in {1..300}; do /bin/kill -0 "$pid" 2>/dev/null || break; /bin/sleep 0.2; done
/bin/kill -0 "$pid" 2>/dev/null && exit 1
# la firma si ricontrolla subito prima dello scambio
if ! /usr/bin/codesign --verify --deep --strict "-R=$req" "$new"; then /usr/bin/open -- "$app"; exit 1; fi
old="$work/old.app"; prev="$work/prev.app"
if [[ "$dest" != "$app" && -e "$dest" ]]; then /bin/mv -- "$dest" "$prev" || { /usr/bin/open -- "$app"; exit 1; }; fi
if /bin/mv -- "$app" "$old" && /bin/mv -- "$new" "$dest"; then
  [[ -e "$prev" ]] && /bin/rm -rf -- "$prev"
  [[ "$relaunch" == 1 ]] && /usr/bin/open -- "$dest"
  /bin/sleep 5; /bin/rm -rf -- "$work"
else
  [[ -e "$old" && ! -e "$app" ]] && /bin/mv -- "$old" "$app"
  [[ -e "$prev" && ! -e "$dest" ]] && /bin/mv -- "$prev" "$dest"
  /usr/bin/open -- "$app"; exit 1
fi
"""


def install(upd: Update, progress=None, relaunch: bool = True) -> Path:
    """Scarica, verifica e prepara la sostituzione. Ritorna lo script da eseguire dopo l'uscita."""
    if not _install_lock.acquire(blocking=False):
        raise UpdateError("un aggiornamento è già in corso")
    try:
        if sys.platform == "win32":
            from .updater_windows import install as windows_install
            return windows_install(upd, progress, relaunch)
        return _install_macos(upd, progress, relaunch)
    except BaseException:
        _install_lock.release()
        raise


def _install_macos(upd: Update, progress, relaunch: bool) -> Path:
    version = strict_version(upd.version)
    if version <= parse_version(__version__):
        raise UpdateError("la versione proposta non è più recente di quella installata")
    v = ".".join(map(str, version))
    if upd.asset_name not in (f"Typeboogie-{v}-macOS-arm64.zip", f"KeyPiano-{v}-macOS-arm64.zip"):
        raise UpdateError("nome del pacchetto non valido")
    app = current_bundle()
    if app is None:
        raise UpdateError("aggiornamento automatico disponibile solo nell'app installata")
    if not _codesign_ok(app):
        raise UpdateError("questa copia non è firmata da Symboolic: scarica la nuova versione e reinstallala a mano")
    if not os.access(app.parent, os.W_OK):
        raise UpdateError(f"non ho i permessi per scrivere in {app.parent}")
    work = Path(tempfile.mkdtemp(prefix="keypiano-update-"))
    try:
        z = work / "update.zip"
        _download(upd, z, progress)
        check_zip(z)
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(z), str(work / "x")], check=True, capture_output=True)
        z.unlink()
        new = next((work / "x" / n for n in APP_NAMES if (work / "x" / n).is_dir()
                    and not (work / "x" / n).is_symlink()), None)
        if new is None:
            raise UpdateError("lo zip non contiene Typeboogie.app")
        if not _codesign_ok(new):
            raise UpdateError("il nuovo pacchetto non è firmato da Symboolic: aggiorna a mano")
        if not _notarized(new):
            raise UpdateError("il nuovo pacchetto non è notarizzato da Apple: aggiorna a mano")
        info = _bundle_info(new)
        if info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("CFBundleShortVersionString") != v:
            raise UpdateError("versione o identificativo del pacchetto non corrispondenti")
        dest = app.parent / new.name   # col cambio di nome l'app nuova va accanto e la vecchia sparisce
        script = work / "swap.sh"
        script.write_text(SWAP_SCRIPT)
        script.chmod(0o700)
        (work / "swap.json").write_text(json.dumps({
            "pid": int(os.environ.get("KEYPIANO_APP_PID", os.getpid())), "app": str(app), "new": str(new),
            "dest": str(dest), "work": str(work), "relaunch": bool(relaunch)}))
        return script
    except Exception as e:
        shutil.rmtree(work, ignore_errors=True)
        if isinstance(e, UpdateError):
            raise
        raise UpdateError(f"aggiornamento non riuscito ({type(e).__name__})") from e


def launch_swap(script: Path):
    try:
        if sys.platform == "win32":
            from .updater_windows import launch_swap as windows_launch
            return windows_launch(script)
        a = json.loads((script.parent / "swap.json").read_text())
        subprocess.Popen(["/bin/zsh", "-f", str(script), str(a["pid"]), a["app"], a["new"], a["dest"], a["work"],
                          "1" if a["relaunch"] else "0", REQUIREMENT],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        # l'helper non è partito: si ripulisce e si può riprovare senza riavviare l'app
        shutil.rmtree(script.parent, ignore_errors=True)
        if _install_lock.locked():
            _install_lock.release()
        raise UpdateError(f"aggiornamento non avviato ({type(e).__name__})") from e
