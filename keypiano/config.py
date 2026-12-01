"""Impostazioni salvate, nome del giocatore e verifica del pacchetto (usati dal motore)."""
from __future__ import annotations

import json
import math

from .engine import Engine, Settings
from .runtime import settings_path
from .styles import STYLES

CONF = settings_path()   # macOS: ~/Library/Application Support/KeyPiano/settings.json, Windows: %APPDATA%\KeyPiano
_OBSOLETE = {"engine"}   # chiavi di versioni precedenti (es. motore Magenta, rimosso)


# Alias anonimi «alla docker», a tema musicale: un musicista e un'indicazione d'esecuzione («Monk Sincopato»).
# Restano neutri (nessun dato del computer) ma si distinguono fra loro: 40 × 30 = 1200 combinazioni.
MUSICIANS = ["Bach", "Mozart", "Chopin", "Debussy", "Satie", "Ravel", "Liszt", "Brahms", "Schumann", "Vivaldi",
             "Verdi", "Puccini", "Rossini", "Scarlatti", "Clementi", "Boulanger", "Mendelssohn", "Gershwin", "Joplin",
             "Ellington", "Monk", "Coltrane", "Mingus", "Parker", "Gillespie", "Davis", "Evans", "Jarrett", "Hancock",
             "Brubeck", "Corea", "Bley", "Simone", "Fitzgerald", "Williams", "Peterson", "Basie", "Tatum", "Garner", "Shorter"]
MARKINGS = ["Allegro", "Andante", "Adagio", "Vivace", "Presto", "Lento", "Dolce", "Cantabile", "Legato", "Staccato",
            "Sincopato", "Pizzicato", "Grazioso", "Maestoso", "Scherzando", "Sostenuto", "Rubato", "Brillante", "Spiritoso",
            "Tranquillo", "Animato", "Espressivo", "Giocoso", "Leggero", "Marcato", "Mosso", "Swing", "Pianissimo",
            "Fortissimo", "Arpeggiato"]


def default_name() -> str:
    """Alias neutro (salvato nelle impostazioni), invece di annunciare in rete il nome del computer."""
    import secrets
    return f"{secrets.choice(MUSICIANS)} {secrets.choice(MARKINGS)}"


def _number(lo: float, hi: float, kind=float):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(v)
        if kind is int and v != int(v):
            raise ValueError(v)
        return kind(v)
    return check


def _choice(options):
    def check(v):
        if not isinstance(v, str) or v not in options():
            raise ValueError(v)
        return v
    return check


def _flag(v):
    if not isinstance(v, bool):
        raise ValueError(v)
    return v


def _text(limit: int):
    def check(v):
        if not isinstance(v, str) or len(v) > limit or any(ord(c) < 32 for c in v):
            raise ValueError(v)
        return v
    return check


def _instruments():
    from .styles import INSTRUMENTS
    return {"auto", *INSTRUMENTS}


# valori ammessi per ogni impostazione: dalla UI (comando «set») e dal file salvato
SETTINGS_SCHEMA = {
    "style": _choice(lambda: STYLES), "improv": _number(0, 1), "quantize": _flag, "auto_base": _flag,
    "base_enabled": _flag, "base_volume": _number(0, 127, int), "melody_volume": _number(0, 127, int),
    "others_volume": _number(0, 127, int), "idle_timeout": _number(1, 600), "tempo_scale": _number(0.5, 2),
    "audio_device": _text(256), "transpose": _number(-5, 6, int), "modulation": _number(0, 3600),
    "octaves": _number(1, 7), "chord_window": _number(0, 0.2), "ritardando": _flag, "enter_wrap": _flag,
    "key_pull": _number(0, 1), "ens_role": _choice(lambda: ("solo", "stage", "player")),
    "player_name": _text(64), "instrument": _choice(_instruments), "turn_bars": _number(1, 64, int),
    "local_monitor": _flag,
}


def coerce_setting(key: str, value):
    """Valore validato per l'impostazione; ValueError se la chiave o il valore non sono ammessi."""
    check = SETTINGS_SCHEMA.get(key)
    if check is None:
        raise ValueError(key)
    return check(value)


def load_settings() -> tuple[Settings, dict]:
    s = Settings()
    extra: dict = {}
    try:
        d = json.loads(CONF.read_text())
        if not isinstance(d, dict):
            d = {}
        for k, v in d.items():
            if hasattr(s, k):
                try:
                    setattr(s, k, coerce_setting(k, v))
                except ValueError:
                    pass                     # valore non valido: resta il predefinito
            elif k not in _OBSOLETE:
                extra[k] = v
        s.key_pull = min(0.5, max(0.0, float(s.key_pull)))   # scala ritarata: il vecchio «Forte» (1) diventa il nuovo massimo
        if s.style not in STYLES:
            s.style = "jazz"
    except Exception:
        pass
    return s, extra


def selftest():
    """Verifica del pacchetto senza interfaccia: KEYPIANO_SELFTEST=1 …/engine/keypiano-engine"""
    import numpy as np
    import fluidsynth
    from .demo import synth_events
    print("libfluidsynth:", fluidsynth.lib)
    eng = Engine(Settings(style="jazz"), realtime=False)
    evs = synth_events()[:60]
    pcm = eng.render(evs[-1].t + 2, evs)
    print("render ok, picco", int(np.abs(pcm).max()))
    from .clock import LinkClock
    c = LinkClock(100)
    print("link ok, bpm", round(c.bpm), "peers", c.peers)
    c.close()
    from .net import Net
    n = Net("selftest", "player", lambda m, p: None)
    print("rete ok, ip", n.ip, "porta", n.uport)
    n.close()
    import sys
    if sys.platform == "win32":
        from .audioinfo import output_devices
        from .engine import list_output_devices
        from .windows_keys import WindowsKeyState
        assert WindowsKeyState().feed(0x100, 0x1E, 0, 0).kind == "char"
        print("audio outputs:", list_output_devices())
        print("output metadata:", len(output_devices()))
    else:
        import pynput.keyboard  # noqa: F401
    print("SELFTEST OK")
