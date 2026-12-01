"""Motore Typeboogie senza interfaccia, pilotato dal pannello (Tauri) via JSON per riga su stdin/stdout.

Eventi (stdout):  {"ev": "state", ...}  {"ev": "notes", ...}  {"ev": "beat", ...}  {"ev": "bar", ...}
                  {"ev": "toast", "text": ...}  {"ev": "quit"}
Comandi (stdin):  {"cmd": "set", "key": ..., "value": ...}  {"cmd": "demo"}  {"cmd": "check_update"}
                  {"cmd": "install_update"}  {"cmd": "permissions"}  {"cmd": "hold", "value": bool}
                  {"cmd": "refresh_devices"}  {"cmd": "quit"}
I log vanno su stderr. Nessun carattere digitato esce dal motore: solo note, battiti e stato.
"""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict, fields

from . import __version__, updater
from .config import CONF, coerce_setting, default_name, load_settings
from .net import normalize_name
from .engine import Engine, Settings, chord_label, list_output_devices
from .keys import KeyWatcher, has_input_permission
from .runtime import automatic_updates, update_mode
from .styles import INSTRUMENTS, STYLES

KEY_IT = ["Do", "Re♭", "Re", "Mi♭", "Mi", "Fa", "Fa♯", "Sol", "La♭", "La", "Si♭", "Si"]
KEY_EN = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]



def _computer_name() -> str:
    if sys.platform != "darwin":
        return ""
    try:
        return subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return ""

class Server:
    def __init__(self):
        self._out = threading.Lock()
        self.settings, self.extra = load_settings()
        if (not self.settings.player_name or self.settings.player_name == _computer_name()
                or re.fullmatch(r"Pianista-[0-9a-f]{4}", self.settings.player_name)):
            # niente nome del computer in rete: chi l'aveva come nome predefinito passa a un alias neutro
            self.settings.player_name = default_name()
        self.engine = Engine(self.settings)
        self.engine.observer = self.send
        self.watcher = KeyWatcher(self._on_key)
        self.update = {"status": "idle", "version": None, "notes": "", "error": ""}
        self._devices_cache = None
        self._dirty = True
        self.running = True

    # ------------------------------------------------------------ io
    def send(self, ev: dict):
        line = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
        with self._out:
            try:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                self.running = False

    def toast(self, text: str, **vars):
        """Avviso per la UI: il testo italiano fa da chiave di traduzione, {nomi} sono le variabili."""
        self.send({"ev": "toast", "key": text, "vars": vars, "text": text.format(**vars) if vars else text})

    def _watch_devices(self):
        """Ogni pochi secondi: elenco uscite aggiornato; segue l'uscita di sistema; ripiega se il dispositivo sparisce."""
        before = {d["id"] for d in (self._devices_cache or [])}
        dflt_before = (self._devices_cache or [{}])[0].get("sub")
        rows = self.devices(refresh=True)
        ids = {d["id"] for d in rows}
        dflt = rows[0].get("sub")
        cur = self.settings.audio_device
        if cur != "default" and cur not in ids:
            self.engine.set_audio_device("default")
            self.settings.audio_device = "default"
            self.toast("{name} non è più collegato: uso l’uscita di sistema.", name=cur)
            self.save()
        elif cur == "default" and dflt_before and dflt and dflt != dflt_before:
            self.engine.set_audio_device("default")     # segue l'uscita scelta in macOS
            self.toast("Uscita di sistema cambiata: ora suono su {name}.", name=dflt)
        elif before and ids != before:
            added = ids - before
            if added:
                self.toast("Nuova uscita audio: {name}.", name=sorted(added)[0])

    # da client queste arrivano dal piano dell'host: vivono solo nella sessione del motore (engine.s),
    # le preferenze locali (self.settings) non le vedono mai e sono le uniche che si salvano
    PLAN_KEYS = ("style", "transpose", "tempo_scale", "modulation")

    def _sync_session(self):
        """Da client, le altre preferenze locali (volumi, strumento, estensione…) valgono anche nella sessione."""
        e = self.engine
        if e.s is not self.settings:
            for f in fields(Settings):
                if f.name not in self.PLAN_KEYS:
                    setattr(e.s, f.name, getattr(self.settings, f.name))

    def save(self):
        CONF.parent.mkdir(parents=True, exist_ok=True)
        CONF.write_text(json.dumps({**asdict(self.settings), **self.extra}, indent=2))

    def _on_key(self, ev):
        self.engine.on_key(ev)

    # ------------------------------------------------------------ stato
    def devices(self, refresh=False):
        if self._devices_cache is None or refresh:
            from .audioinfo import output_devices
            info = output_devices()
            names = list_output_devices()
            dflt = next((d for d in info.values() if d.is_default), None)
            rows = [{"id": "default", "name": "Predefinita di sistema", "sub": dflt.name if dflt else "",
                     "transport": dflt.transport if dflt else "", "lat": (round(dflt.latency_ms) if dflt.latency_ms is not None else None) if dflt else 0,
                     "wireless": bool(dflt and dflt.wireless)}]
            for n in names:
                d = info.get(n)
                rows.append({"id": n, "name": n, "sub": "", "transport": d.transport if d else "",
                             "lat": (round(d.latency_ms) if d.latency_ms is not None else None) if d else 0, "wireless": bool(d and d.wireless)})
            self._devices_cache = rows
        return self._devices_cache

    def state(self) -> dict:
        e, s = self.engine, self.settings
        st = e.style
        key_pc = (e.home_pc + e.transpose) % 12
        with e._lock:
            step = e.step
            if not e.base_active and (not e.ens or e.ens.is_stage):
                # base in pausa: il giro è fermo e ripartirà da qui al primo tasto (vedi Engine._start_base)
                step = e.prog_origin + (e._resume_rel or 0)
            elif e.ens and e.ens.paused_rel is not None:
                step = e.prog_origin + e.ens.paused_rel       # client: giro fermo sull'host
            ch, _, _ = e.chord_at(step)
            rel = step - e.prog_origin
        ens = None
        if e.ens:
            es = e.ens.status()
            peers = [{"id": p.id, "name": p.name, "role": p.role,
                      "instr": INSTRUMENTS.get(p.instr, ("Automatico", 0, 0))[0]} for p in es["peers"]]
            ens = {"role": es["role"], "peers": peers, "baton": e.ens.name_of(es["baton"]) if es["baton"] else None,
                   "me_solo": es["solo"], "stage": es["stage"].name if es["stage"] else None,
                   "stats": es["stats"], "has_plan": es["has_plan"],
                   "legacy_discovery": e.ens.net.legacy_discovery}
        return {
            "ev": "state", "version": __version__, "frozen": updater.FROZEN,
            "platform": sys.platform, "automatic_updates": automatic_updates(), "update_mode": update_mode(),
            "audio_buffer_ms": e.output_buffer_ms,
            "enabled": e.enabled, "base_active": e.base_active, "playing": e.enabled and e.base_active,
            "settings": asdict(e.s),   # valori in uso: da client quelli della sessione
            "styles": [{"key": k, "name": v.name, "bpm": v.bpm} for k, v in STYLES.items()],
            "key": {"pc": key_pc, "it": KEY_IT[key_pc], "en": KEY_EN[key_pc], "transpose": e.transpose,
                    "home": e.home_pc, "pending": e.pending_t},
            "bpm": round(st.bpm * s.tempo_scale) if not e.ens else round(60 / (e.step_sec * 4)),
            "chord": chord_label(ch, key_pc), "beat": (rel // 4) % 4, "bar": rel // 16 + 1,
            "progression": [chord_label(c, key_pc) for c in self._progression()],
            "prog_index": self._prog_index(rel),
            "prog_bars": round(e.style.total_steps / 16), "prog_bar": (rel % e.style.total_steps) // 16 + 1,
            "devices": self.devices(), "ensemble": ens,
            "instruments": [{"key": k, "label": v[0]} for k, v in INSTRUMENTS.items()],
            "permission": self.watcher.running if sys.platform == "win32" else has_input_permission(),
            "update": self.update,
        }

    def _progression(self):
        from .engine import transpose_chord
        return [transpose_chord(c, self.engine.transpose) for c in self.engine.style.progression]

    def _prog_index(self, rel):
        st = self.engine.style
        pos, acc = rel % st.total_steps, 0
        for i, c in enumerate(st.progression):
            acc += int(round(c.bars * 16))
            if pos < acc:
                return i
        return 0

    # ------------------------------------------------------------ comandi
    def handle(self, m: dict):
        cmd = m.get("cmd")
        e, s = self.engine, self.settings
        as_client = bool(e.ens and not e.ens.is_stage)
        if cmd == "set":
            k, v = m.get("key"), m.get("value")
            try:
                if k == "base":
                    if v not in ("off", "auto", "always"):
                        raise ValueError(v)
                elif k == "enabled":
                    if not isinstance(v, bool):
                        raise ValueError(v)
                else:
                    v = coerce_setting(k, v)
            except ValueError:
                print(f"set rifiutato: {str(k)[:40]!r}", file=sys.stderr, flush=True)
                self.push()
                return
            if k not in self.PLAN_KEYS and e.s is not s and hasattr(e.s, k):
                setattr(e.s, k, v)                   # da client: preferenza locale valida anche nella sessione
            if k == "style":
                if as_client:
                    e.ens.request("style", v); self.toast("Richiesta inviata all’host: la applica per tutti.")
                elif v in STYLES:
                    e.set_style(v)
            elif k == "tempo_scale":
                if as_client:
                    e.ens.request("tempo", v)
                else:
                    s.tempo_scale = float(v)
                    if e.ens:
                        e.ens.clock.set_bpm(e.style.bpm * s.tempo_scale); e.ens.send_plan()
                    else:
                        e.reset_clock()
            elif k == "transpose":
                if as_client:
                    e.ens.request("key", v); self.toast("Richiesta inviata all’host: la applica per tutti.")
                else:
                    e.request_key(v)
            elif k == "modulation":
                e.ens.request("mod", v) if as_client else e.set_modulation(v)
            elif k == "idle_timeout":
                e.set_idle_timeout(v)
                s.idle_timeout = v
            elif k == "base":
                for t in {id(s): s, id(e.s): e.s}.values():
                    t.base_enabled = v != "off"; t.auto_base = v == "auto"
                with e._lock:
                    if v == "always":
                        e._start_base()
                    elif v == "off":
                        e.base_active = False; e.all_off(); e._notify()
            elif k in ("base_volume", "melody_volume", "others_volume"):
                setattr(s, k, v); e.apply_volumes()
            elif k == "enabled":
                e.set_enabled(v)
            elif k == "audio_device":
                try:
                    real = e.set_audio_device(v)
                except RuntimeError as ex:
                    self.toast(str(ex))
                    self.push()
                    return
                s.audio_device = real                # anche nelle preferenze locali (da client e.s è la sessione)
                if real != v:
                    self.toast("{name} non disponibile: uso l’uscita di sistema.", name=v)
            elif k == "ens_role":
                s.ens_role = v
                if v == "solo":
                    e.stop_ensemble()
                else:
                    try:
                        e.start_ensemble(v, s.player_name)
                    except Exception as ex:
                        s.ens_role = "solo"; self.toast("Ensemble non avviato: {err}", err=str(ex))
            elif k == "instrument":
                s.instrument = v
                if e.ens:
                    e.ens.set_instrument(v); e._apply_sound()
            elif k == "player_name":
                s.player_name = normalize_name(v) or default_name()
                if e.ens:
                    e.ens.net.name = s.player_name
            elif hasattr(s, k):
                setattr(s, k, v)
            self._sync_session()
            self.save()
        elif cmd == "demo":
            threading.Thread(target=self._demo, daemon=True).start()
        elif cmd == "hold":
            e.hold = bool(m.get("value"))
            if e.hold:
                e.all_off()
        elif cmd == "permissions":
            if sys.platform == "darwin":
                has_input_permission(prompt=True)
                subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"])
        elif cmd == "refresh_devices":
            self.devices(refresh=True)
        elif cmd == "check_update":
            threading.Thread(target=self._check_update, args=(True,), daemon=True).start()
        elif cmd == "install_update":
            threading.Thread(target=self._install_update, daemon=True).start()
        elif cmd == "quit":
            self.running = False
        self.push()


    def _demo(self):
        from .demo import synth_events
        evs = synth_events()
        t0 = time.perf_counter()
        for ev in evs:
            if not self.running:
                return
            d = ev.t - (time.perf_counter() - t0)
            if d > 0:
                time.sleep(d)
            ev.t = time.perf_counter()
            self.engine.on_key(ev)

    def _check_update(self, manual=False):
        if not automatic_updates():
            if manual:
                self.toast("Versione di sviluppo: si aggiorna con git pull.")
            return
        self.update = {**self.update, "status": "checking"}; self.push()
        try:
            upd = updater.check()
        except updater.UpdateError as ex:
            self.update = {"status": "error", "version": None, "notes": "", "error": str(ex)}
            self.push(); return
        if upd is None:
            self.update = {"status": "latest", "version": __version__, "notes": "", "error": ""}
            if manual:
                self.toast("Hai già l’ultima versione ({v}).", v=__version__)
        else:
            self._upd = upd
            self.update = {"status": "available", "version": upd.version, "notes": upd.notes[:600], "error": "", "url": upd.page}
        self.push()

    def _install_update(self):
        if update_mode() != "auto":   # Windows: si aggiorna a mano dalla pagina della release
            return
        upd = getattr(self, "_upd", None)
        if not upd:
            return
        try:
            def prog(f):
                self.update = {**self.update, "status": "downloading", "progress": round(f, 2)}
                self.push()
            script = updater.install(upd, progress=prog)
        except Exception as ex:
            self.update = {**self.update, "status": "error", "error": str(ex)}
            self.push(); return
        self.update = {**self.update, "status": "restarting"}
        self.push()
        try:
            updater.launch_swap(script)
        except updater.UpdateError as ex:
            self.update = {**self.update, "status": "error", "error": str(ex)}
            self.push(); return
        self.send({"ev": "quit"})
        self.running = False

    def push(self):
        try:
            self.send(self.state())
        except Exception as ex:
            print("state:", ex, file=sys.stderr, flush=True)

    # ------------------------------------------------------------ main
    def run(self):
        if self.settings.ens_role in ("stage", "player"):
            try:
                self.engine.start_ensemble(self.settings.ens_role, self.settings.player_name)
            except Exception as ex:
                print("ensemble:", ex, file=sys.stderr)
        perm = has_input_permission(prompt=True)
        if not perm:
            print("permesso Monitoraggio input mancante", file=sys.stderr, flush=True)
        self.watcher.start()

        def stdin_loop():
            for line in sys.stdin:
                line = line.strip()
                if not line or len(line) > 65536:        # comandi della UI: una riga JSON piccola
                    continue
                try:
                    self.handle(json.loads(line))
                except Exception as ex:
                    print("cmd:", ex, file=sys.stderr, flush=True)
            self.running = False
        threading.Thread(target=stdin_loop, daemon=True).start()

        if automatic_updates():
            threading.Timer(15, self._check_update).start()
        last_upd = time.monotonic()
        last_dev = time.monotonic()
        while self.running:
            self.push()
            time.sleep(0.5)
            if not perm and has_input_permission():
                # permesso appena concesso: il listener creato senza permesso resta sordo, se ne crea uno nuovo
                perm = True
                print("permesso Monitoraggio input concesso: riavvio l'ascolto dei tasti", file=sys.stderr, flush=True)
                try:
                    self.watcher.stop()
                except Exception:
                    pass
                self.watcher = KeyWatcher(self._on_key)
                self.watcher.start()
            if time.monotonic() - last_dev > 3:
                last_dev = time.monotonic()
                try:
                    self._watch_devices()
                except Exception as ex:
                    print("devices:", ex, file=sys.stderr, flush=True)
            if automatic_updates() and time.monotonic() - last_upd > 6 * 3600:
                last_upd = time.monotonic()
                threading.Thread(target=self._check_update, daemon=True).start()
        self.save()
        self.watcher.stop()
        self.engine.stop()


def main():
    if os.environ.get("KEYPIANO_SELFTEST"):
        from .config import selftest
        return selftest()
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    print(f"keypiano-engine {__version__} pid {os.getpid()}", file=sys.stderr, flush=True)
    Server().run()
    os._exit(0)


if __name__ == "__main__":
    main()
