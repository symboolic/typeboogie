"""Verified per-user NSIS upgrades, launched only after the app has exited."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__, updater


def powershell() -> str:
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) /
               "System32/WindowsPowerShell/v1.0/powershell.exe")


def _identity(path: Path) -> dict:
    # The file path is passed as environment data, never interpolated into code.
    command = """$ErrorActionPreference = 'Stop'
$s = Get-AuthenticodeSignature -LiteralPath $env:KEYPIANO_VERIFY_FILE
if ($s.Status -ne 'Valid' -or -not $s.SignerCertificate) {
    throw 'Firma Authenticode non valida o assente: aggiorna a mano.'
}
@{ signer = $s.SignerCertificate.Thumbprint;
   version = (Get-Item -LiteralPath $env:KEYPIANO_VERIFY_FILE).VersionInfo.ProductVersion
} | ConvertTo-Json -Compress
"""
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        env={**os.environ, "KEYPIANO_VERIFY_FILE": str(path)},
        capture_output=True, check=False, text=True, encoding="utf-8", errors="replace", timeout=45,
        creationflags=0x08000000)
    if result.returncode:
        raise updater.UpdateError("firma Authenticode non valida o assente: aggiorna a mano")
    try:
        identity = json.loads(result.stdout)
        if not identity.get("signer"):
            raise ValueError("missing signer")
        return identity
    except (ValueError, TypeError) as exc:
        raise updater.UpdateError("identità della firma non disponibile") from exc


def current_app() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    app = Path(sys.executable).resolve().parent.parent / "keypiano.exe"
    return app if app.is_file() else None


def install(upd: updater.Update, progress=None, relaunch=True) -> Path:
    if (not updater.WINDOWS_ASSET_RE.fullmatch(upd.asset_name)
            or upd.asset_name not in (f"{brand}-{upd.version}-windows-x64-setup.exe"
                                      for brand in ("Typeboogie", "KeyPiano"))
            or updater.parse_version(upd.version) <= updater.parse_version(__version__)):
        raise updater.UpdateError("versione o nome del pacchetto non valido")
    app = current_app()
    if app is None or not os.access(app.parent, os.W_OK):
        raise updater.UpdateError("aggiornamento disponibile solo nell’app installata per l’utente")
    installed = _identity(app)  # Unsigned development builds cannot auto-upgrade.
    work = Path(tempfile.mkdtemp(prefix="keypiano-update-"))
    try:
        installer = work / upd.asset_name
        updater._download(upd, installer, progress)
        candidate = _identity(installer)
        if candidate["signer"] != installed["signer"]:
            raise updater.UpdateError("il nuovo pacchetto ha una firma diversa: aggiorna a mano")
        if candidate.get("version") != upd.version:
            raise updater.UpdateError("versione dell’installer non corrispondente")
        # JSON stores paths and PIDs without PowerShell escaping or interpolation.
        (work / "update.json").write_text(json.dumps({
            "app": str(app), "installer": str(installer), "relaunch": bool(relaunch),
            "pids": [int(os.environ.get("KEYPIANO_APP_PID", os.getpid())), os.getpid()],
        }), encoding="utf-8")
        script = work / "install.ps1"
        script.write_text("""$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'update.json') -Raw -Encoding UTF8 | ConvertFrom-Json
try {
    $deadline = (Get-Date).AddSeconds(60)
    while (@($config.pids | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue }).Count) {
        if ((Get-Date) -gt $deadline) { throw 'Typeboogie non si è chiuso.' }
        Start-Sleep -Milliseconds 200
    }
    $target = Split-Path $config.app -Parent
    # NSIS requires /D to be last, with its path unquoted even when it has spaces.
    $process = Start-Process -FilePath $config.installer -ArgumentList @('/S', ('/D=' + $target)) -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw ('Installer: ' + $process.ExitCode) }
    if ($config.relaunch) { Start-Process -FilePath $config.app -WorkingDirectory $target }
    Remove-Item -LiteralPath $PSScriptRoot -Recurse -Force
} catch {
    $_ | Out-File -LiteralPath (Join-Path $PSScriptRoot 'error.log') -Encoding UTF8
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show('Aggiornamento non riuscito. Puoi riaprire Typeboogie e riprovare dalla pagina delle release.', 'Typeboogie') | Out-Null
}
""", encoding="utf-8-sig")
        return script
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def launch_swap(script: Path):
    subprocess.Popen(
        [powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000200)
