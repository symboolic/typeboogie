"""Ponte di sviluppo: serve desktop/ui e collega il pannello al motore vero (SSE + POST), senza Tauri.

uv run python tests/ui_bridge.py [porta]   →  http://127.0.0.1:8780
Il motore usa impostazioni e log in una cartella temporanea privata (non tocca le impostazioni reali).
"""
import hmac
import http.cookies
import http.server
import json
import secrets
import os
import queue
import subprocess
import tempfile
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "desktop" / "ui"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8780
DEV_DIR = Path(tempfile.mkdtemp(prefix="keypiano-dev-"))   # privata (0700): niente percorsi fissi in /tmp
env = {**os.environ, "KEYPIANO_CONF": str(DEV_DIR / "settings.json"), "HOMEBREW_PREFIX": "/opt/homebrew", "PYTHONPATH": str(ROOT)}
eng = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "keypiano.server"], cwd=ROOT, env=env,
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(DEV_DIR / "engine.log", "w"),
                       text=True, bufsize=1)
clients: list[queue.Queue] = []
lock = threading.Lock()


def pump():
    for line in eng.stdout:
        with lock:
            for q in clients:
                q.put(line.rstrip("\n"))


threading.Thread(target=pump, daemon=True).start()


# Sicurezza del ponte (solo sviluppo, ma pilota il motore vero):
#  - Host deve essere 127.0.0.1/localhost sulla nostra porta (contro il DNS rebinding);
#  - Origin, se presente, deve essere la stessa origine;
#  - /events e /cmd richiedono il cookie di sessione, generato a ogni avvio e dato solo con la pagina
#    (SameSite=Strict: un altro sito non può farlo inviare dal browser).
TOKEN = secrets.token_urlsafe(24)
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ORIGINS = {f"http://{h}" for h in HOSTS}


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(UI), **k)

    def log_message(self, *a):
        pass

    def _allowed(self, need_token: bool) -> bool:
        if self.headers.get("Host", "") not in HOSTS:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ORIGINS:
            return False
        if need_token:
            cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
            got = cookie.get("kp_bridge")
            if not got or not hmac.compare_digest(got.value, TOKEN):
                return False
        return True

    def _deny(self):
        self.send_response(403)
        self.end_headers()

    def end_headers(self):
        if self.path in ("/", "/index.html"):
            self.send_header("Set-Cookie", f"kp_bridge={TOKEN}; Path=/; SameSite=Strict; HttpOnly")
        super().end_headers()

    def do_GET(self):
        if self.path != "/events":
            return super().do_GET() if self._allowed(False) else self._deny()
        if not self._allowed(True):
            return self._deny()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        q = queue.Queue()
        with lock:
            clients.append(q)
        try:
            while True:
                line = q.get()
                self.wfile.write(f"data: {line}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with lock:
                clients.remove(q)

    def do_POST(self):
        if self.path != "/cmd" or not self._allowed(True):
            return self._deny()
        length = int(self.headers.get("Content-Length", 0))
        if length > 65536:
            return self._deny()
        body = self.rfile.read(length).decode()
        try:
            json.loads(body)                    # solo un comando JSON per volta, niente righe extra
        except ValueError:
            return self._deny()
        eng.stdin.write(body.replace("\n", " ").strip() + "\n")
        eng.stdin.flush()
        self.send_response(204)
        self.end_headers()


print(f"http://127.0.0.1:{PORT}", flush=True)
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
