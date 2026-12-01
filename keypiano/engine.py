"""Motore audio: FluidSynth + clock della base + scheduler eventi."""
from __future__ import annotations

import heapq
import itertools
import math
import os
import random
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import sys  # noqa: E402

from .runtime import audio_driver, device_setting  # noqa: E402
from .synth import load_fluidsynth  # noqa: E402

FROZEN = getattr(sys, "frozen", False)
# libfluidsynth inclusa nel pacchetto (macOS: lib/…dylib, Windows: bin/…dll) o, in sviluppo, Homebrew / asset preparati
fluidsynth = load_fluidsynth()

from .improviser import Context, RuleImproviser  # noqa: E402
from .keys import KeyEvent  # noqa: E402
from .styles import BASS, COMP, DOM7, DRUMS, MELODY, MIXO, PAD, STYLES, Chord, Style  # noqa: E402

# Modulazioni automatiche: spostamento (semitoni) -> peso. Quarte/quinte le più frequenti.
MOD_MOVES = {5: 3.0, -5: 3.0, 2: 1.5, -2: 1.5, 3: 1.0, -3: 1.0, 1: 0.4, -1: 0.4}


def wrap_t(t: int) -> int:
    """Trasposizione nell'intervallo -5..+6, per restare vicini al registro d'origine."""
    return (t + 5) % 12 - 5


def transpose_chord(ch: Chord, t: int) -> Chord:
    if t == 0:
        return ch
    return Chord(ch.name, (ch.root + t) % 12, ch.tones, ch.scale, ch.bars,
                 None if ch.bass is None else (ch.bass + t) % 12)

_PC = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"]
_KEY_LETTER = [0, 1, 1, 2, 2, 3, 3, 4, 5, 5, 6, 6]   # lettera della tonica (C=0 … B=6), come i nomi delle tonalità: D♭, E♭, F♯, A♭, B♭
_NAT = [0, 2, 4, 5, 7, 9, 11]
_DEG_ROOT = [0, 1, 1, 2, 2, 3, 3, 4, 5, 5, 6, 6]    # intervallo dalla tonica -> grado (tritono = ♯4)
_DEG_BASS = [0, 1, 1, 2, 2, 3, 4, 4, 5, 5, 6, 6]    # intervallo dalla fondamentale -> grado (tritono = ♭5)


def _spell(pc: int, ref_pc: int, ref_letter: int, degrees: list[int]) -> str:
    letter = (ref_letter + degrees[(pc - ref_pc) % 12]) % 7
    alt = (pc - _NAT[letter] + 6) % 12 - 6
    return "CDEFGAB"[letter] + ("♯" * alt if alt > 0 else "♭" * -alt)


def chord_label(ch: Chord, key_pc: int | None = None) -> str:
    """Nome dell'accordo coerente con la trasposizione (il nome nello stile è quello d'origine).
    Con la tonalità, fondamentale e basso si scrivono con le lettere giuste (D/F♯, non D/G♭)."""
    import re
    suffix = re.sub(r"^[A-G][#b]?", "", ch.name.split("/")[0])
    if key_pc is None:
        root = _PC[ch.root % 12]
        bass = None if ch.bass is None else _PC[ch.bass % 12]
    else:
        root = _spell(ch.root % 12, key_pc % 12, _KEY_LETTER[key_pc % 12], _DEG_ROOT)
        bass = None
        if ch.bass is not None:
            rl = "CDEFGAB".index(root[0])
            bass = _spell(ch.bass % 12, ch.root % 12, rl, _DEG_BASS)
    return root + suffix + ("" if bass is None else "/" + bass)


def list_output_devices() -> list[str]:
    """Device di uscita CoreAudio visti da FluidSynth (elenco aggiornato a ogni chiamata)."""
    import ctypes
    fl = fluidsynth._fl
    cb_t = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p)
    fe = fl.fluid_settings_foreach_option
    fe.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, cb_t]
    fl.new_fluid_settings.restype = ctypes.c_void_p
    fl.delete_fluid_settings.argtypes = [ctypes.c_void_p]
    st = fl.new_fluid_settings()
    out: list[str] = []
    cb = cb_t(lambda _d, _n, opt: out.append(opt.decode("utf-8", "replace")))
    try:
        fe(st, device_setting().encode("ascii"), None, cb)
    finally:
        fl.delete_fluid_settings(st)
    return [d for d in out if d != "default"]


DEFAULT_SF = Path(os.environ.get(
    "KEYPIANO_SF2",
    Path(sys._MEIPASS) / "assets/GeneralUser-GS.sf2" if FROZEN
    else Path(__file__).resolve().parents[1] / "assets/audio/GeneralUser-GS.sf2"))   # scaricato da scripts/fetch_assets.py


@dataclass
class Settings:
    style: str = "jazz"
    improv: float = 0.5          # 0..1
    base_volume: int = 85        # 0..127
    melody_volume: int = 110
    quantize: bool = False
    auto_base: bool = True       # base solo mentre scrivi
    base_enabled: bool = True
    idle_timeout: float = 10.0   # secondi senza tasti prima del fade
    tempo_scale: float = 1.0
    audio_device: str = "default"  # nome CoreAudio, "default" = uscita di sistema
    transpose: int = 0           # semitoni rispetto alla tonalità d'origine dello stile (-5..+6)
    modulation: float = 240.0    # intervallo medio (s) fra modulazioni automatiche (rare), 0 = spente
    octaves: float = 4.0         # estensione della melodia in ottave
    chord_window: float = 0.025  # secondi: tasti entro questa finestra = accordo (0 = spento)
    ritardando: bool = True      # «solo mentre scrivo»: in pausa rallenta e chiude il giro a fine battuta (False = dissolvenza storica)
    enter_wrap: bool = True      # Invio ripetuti: la cadenza riparte dall'alto (False = comportamento storico)
    key_pull: float = 0.0        # peso extra della posizione orizzontale del tasto (0 = spento, 0.2 leggero, 0.5 forte)
    # --- ensemble (ignorati in modalità singola)
    ens_role: str = "solo"       # solo | stage | player
    player_name: str = ""
    instrument: str = "auto"
    turn_bars: int = 8           # battute per turno da solista
    local_monitor: bool = False  # client: suona anche in locale
    others_volume: int = 110     # volume delle note degli altri partecipanti (0..127)


class Engine:
    def __init__(self, settings: Settings | None = None, soundfont: Path = DEFAULT_SF,
                 realtime: bool = True, samplerate: int = 44100, audio: bool = True):
        self.s = settings or Settings()
        self.realtime = realtime
        self.samplerate = samplerate
        self.synth = fluidsynth.Synth(gain=0.85, samplerate=float(samplerate))
        self.synth.setting("synth.polyphony", 128)
        if realtime and audio:
            dev = self.s.audio_device if self.s.audio_device in list_output_devices() else "default"
            if sys.platform == "win32":
                # Synth.start apre anche gli ingressi MIDI: qui serve solo l'audio
                self.synth.setting("audio.driver", audio_driver())
                self.synth.setting(device_setting(), dev)
                self.synth.audio_driver = fluidsynth.new_fluid_audio_driver(self.synth.settings, self.synth.synth)
                if not self.synth.audio_driver:
                    self.synth.delete()
                    raise RuntimeError("Impossibile avviare l'uscita audio")
            else:
                self.synth.start(driver=audio_driver(), device=dev)
        self.sfid = self.synth.sfload(str(soundfont))
        if self.sfid < 0:
            self.synth.delete()
            raise RuntimeError(f"SoundFont non valido o mancante: {soundfont}")
        self.synth.set_reverb(roomsize=0.75, damping=0.4, width=0.9, level=0.8)
        self.rng = random.Random()
        self.generator = RuleImproviser()

        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._heap: list = []
        self._seq = itertools.count()
        self._gen: dict[tuple[int, int], int] = {}   # generazione nota per noteoff sicuri

        self.vtime = 0.0                 # tempo virtuale (modalità offline)
        self.enabled = True
        self.hold = False               # la UI sta mostrando l'avviso del permesso: niente accompagnamento finché non si chiude
        self.base_active = not self.s.auto_base
        self.fade = 1.0
        self.last_key = -1e9
        self._rit: tuple[int, float, int] | None = None   # rallentando: (step d'inizio, tempo d'inizio, step totali)
        self._resume_rel: int | None = None   # dopo il rallentando: posizione nel giro (inizio battuta) da cui riprendere
        self.t0 = self.now()
        self.step = 0
        self.on_state_change = None     # callback(str) per la UI
        self._grp_t = -1e9              # inizio del gruppo di tasti corrente
        self._grp: list[int] = []       # note del gruppo
        self._grp_x = 0.5
        self.transpose = wrap_t(self.s.transpose)
        self.prog_origin = 0            # step in cui (ri)parte il giro armonico
        self.pivot = None               # (step inizio, accordo V7, nuova trasposizione)
        self.pending_t: int | None = None
        self._mod_due = self._next_mod_time(self.now())
        self.ens = None                 # Ensemble attivo (modalità collaborativa) o None
        self._local_s: Settings | None = None   # da client: le preferenze locali, intatte mentre self.s è la sessione
        self.observer = None            # callback(dict) per la UI (pannello Tauri); None = nessun evento
        self.apply_style()

        self._running = True
        if realtime:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="keypiano-engine")
            self._thread.start()

    # ------------------------------------------------------------------ tempo
    def now(self) -> float:
        return time.perf_counter() if self.realtime else self.vtime

    @property
    def style(self) -> Style:
        return STYLES[self.s.style]

    @property
    def output_buffer_ms(self) -> float | None:
        """Windows: dimensione della coda DirectSound (non è una misura della latenza). macOS: None."""
        if sys.platform != "win32":
            return None
        periods = self.synth.get_setting("audio.periods")
        frames = self.synth.get_setting("audio.period-size")
        if isinstance(periods, (int, float)) and isinstance(frames, (int, float)):
            return periods * frames / self.samplerate * 1000
        return None

    @property
    def step_sec(self) -> float:
        if self.ens:
            return self.ens.clock.step_sec
        return 60.0 / (self.style.bpm * self.s.tempo_scale) / 4

    def _tick_time(self, step: int) -> float:
        if self.ens:
            t = self.ens.clock.time_of_step(step)
            if (step - self.prog_origin) % 4 == 2:
                t += self.style.swing * 2 * self.step_sec
            return t
        t = self._base_time(step)
        if step % 4 == 2:
            t += self.style.swing * 2 * self.step_sec * self._rit_factor(step)
        return t

    RIT_SLOW = 1.2   # a fine rallentando ogni step dura (1 + RIT_SLOW) volte il normale

    def _rit_factor(self, step: int) -> float:
        if not self._rit or step < self._rit[0]:
            return 1.0
        s0, _, n = self._rit
        return 1 + self.RIT_SLOW * ((step - s0) / n) ** 2

    def _base_time(self, step: int) -> float:
        """Istante dello step senza swing; durante il rallentando gli step si allungano progressivamente."""
        if not self._rit or step < self._rit[0]:
            return self.t0 + step * self.step_sec
        s0, t_s0, _ = self._rit
        return t_s0 + self.step_sec * sum(self._rit_factor(j) for j in range(s0, step))

    def _cancel_rit(self):
        """Un tasto durante il rallentando: si riprende a tempo pieno da dove si è arrivati."""
        if self._rit:
            nxt = self._base_time(self.step)
            self._rit = None
            self.t0 = nxt - self.step * self.step_sec

    # ------------------------------------------------------------------ setup
    def apply_style(self):
        with self._lock:
            self._apply_sound()
            if self.ens and self.ens.is_stage:
                self.ens.clock.set_bpm(self.style.bpm * self.s.tempo_scale)
            self.reset_clock()
            self.generator.reset()

    def _apply_sound(self):
        """Strumenti, riverberi e volumi dello stile corrente."""
        with self._lock:
            st = self.style
            self.all_off()
            for ch, (bank, preset) in st.programs.items():
                self.synth.program_select(ch, self.sfid, bank, preset)
            for ch in (COMP, BASS, PAD, DRUMS):
                self.synth.cc(ch, 91, st.reverb)
            self.synth.cc(MELODY, 91, st.melody_reverb)
            self.synth.cc(PAD, 91, min(127, st.reverb + 20))
            if self.ens and self.ens.instr:
                from .styles import INSTRUMENTS
                _, bank, preset = INSTRUMENTS[self.ens.instr]
                self.synth.program_select(MELODY, self.sfid, bank, preset)
            self.apply_volumes()

    def reset_clock(self):
        with self._lock:
            if self.ens:
                self.ens.reset_clock()
                return
            self._rit = None
            self._resume_rel = None
            self.t0 = self.now()
            self.step = 0
            self.prog_origin = 0
            if self.pivot:                  # modulazione a metà: applicala subito
                self._set_transpose(self.pivot[2])
                self.pivot = None
            if self.pending_t is not None:
                self._set_transpose(self.pending_t)
                self.pending_t = None

    # ------------------------------------------------------------------ tonalità
    @property
    def home_pc(self) -> int:
        return self.style.progression[0].root

    def _set_transpose(self, t: int):
        self.transpose = wrap_t(t)
        self.s.transpose = self.transpose

    def _next_mod_time(self, now: float) -> float:
        m = self.s.modulation
        return now + m * self.rng.uniform(0.6, 1.4) if m > 0 else float("inf")

    def request_key(self, t: int):
        """Cambio tonalità dal menu: se la base suona, modula con un accordo di dominante."""
        with self._lock:
            t = wrap_t(t)
            if self.base_active and self.enabled and self.s.base_enabled:
                self.pending_t = t
            else:
                self._set_transpose(t)
            if self.ens:
                self.ens.send_plan()

    def set_modulation(self, mean_sec: float):
        with self._lock:
            self.s.modulation = mean_sec
            self._mod_due = self._next_mod_time(self.now())
            if self.ens:
                self.ens.send_plan()

    def set_idle_timeout(self, seconds: float):
        """Ricalcola la pausa dall'ultimo tasto, annullando il rallentando precedente."""
        with self._lock:
            if seconds == self.s.idle_timeout:
                return
            self.s.idle_timeout = seconds
            if self.s.auto_base and self.base_active:
                self._cancel_rit()
                self.fade = 1.0

    def _start_pivot(self, step: int, new_t: int):
        root = (self.home_pc + new_t + 7) % 12
        self.pivot = (step, Chord("V7", root, DOM7, MIXO, 1.0), wrap_t(new_t))

    def chord_at(self, step: int) -> tuple[Chord, int, Chord]:
        st = self.style
        if self.pivot:
            p0, pch, new_t = self.pivot
            if p0 <= step < p0 + 16:
                first = transpose_chord(st.progression[0], new_t)
                return pch, step - p0, first
            if step >= p0 + 16:
                ch, s_in, nxt = st.chord_at(step - (p0 + 16))
                return transpose_chord(ch, new_t), s_in, transpose_chord(nxt, new_t)
        ch, s_in, nxt = st.chord_at(step - self.prog_origin)
        return transpose_chord(ch, self.transpose), s_in, transpose_chord(nxt, self.transpose)

    def _key_logic(self, step: int, t: float):
        """Chiamata a ogni tick: avvia/chiude le modulazioni sui confini di battuta."""
        if self.pivot and step >= self.pivot[0] + 16:
            self._set_transpose(self.pivot[2])
            self.prog_origin = self.pivot[0] + 16
            self.pivot = None
            self.generator.reset()
        if self.pivot or (step - self.prog_origin) % 16:
            return
        if self.pending_t is not None:
            if self.pending_t != self.transpose:
                self._start_pivot(step, self.pending_t)
            self.pending_t = None
            return
        st = self.style
        prog = (step - self.prog_origin) % st.total_steps
        if prog == st.total_steps - 16 and t >= self._mod_due:
            moves = list(MOD_MOVES)
            mv = self.rng.choices(moves, [MOD_MOVES[m] for m in moves])[0]
            self._start_pivot(step, self.transpose + mv)
            self._mod_due = self._next_mod_time(t)

    def apply_volumes(self):
        with self._lock:
            self.synth.cc(MELODY, 7, self.s.melody_volume)
            for ch, rel in ((COMP, 1.0), (BASS, 1.0), (PAD, 0.8), (DRUMS, 0.9)):
                self.synth.cc(ch, 7, int(self.s.base_volume * rel))
            if self.ens:
                self.ens.apply_volumes()

    def set_audio_device(self, name: str) -> str:
        """Riavvia il driver audio sul device indicato. Ritorna il device effettivo."""
        if not self.realtime:
            return name
        if name != "default" and name not in list_output_devices():
            name = "default"
        with self._lock:
            self.all_off()
            if self.synth.audio_driver:
                fluidsynth.delete_fluid_audio_driver(self.synth.audio_driver)
                self.synth.audio_driver = None
            self.synth.setting(device_setting(), name)
            drv = fluidsynth.new_fluid_audio_driver(self.synth.settings, self.synth.synth)
            if not drv and name != "default":
                name = "default"
                self.synth.setting(device_setting(), name)
                drv = fluidsynth.new_fluid_audio_driver(self.synth.settings, self.synth.synth)
            self.synth.audio_driver = drv
            if not drv:
                raise RuntimeError("Impossibile avviare l'uscita audio")
            self.s.audio_device = name
        return name

    def set_style(self, key: str):
        self.s.style = key
        self.apply_style()

    def set_generator(self, gen):
        with self._lock:
            self.generator = gen

    def set_enabled(self, on: bool):
        with self._lock:
            self.enabled = on
            if not on:
                self.base_active = False
                self.all_off()
            elif not self.s.auto_base and self.s.base_enabled:
                self._start_base()
        self._notify()

    def all_off(self):
        with self._lock:
            self._heap.clear()
            self._gen.clear()
            self._grp = []
            channels = [MELODY, COMP, BASS, PAD, DRUMS]
            if self.ens:
                channels.extend(ch for ch, _ in self.ens.peer_ch.values())
                self.ens._pending = 0  # le note remote appena cancellate non sono più in coda
            for ch in channels:
                self.synth.all_notes_off(ch)

    # ------------------------------------------------------------------ scheduler
    def _at(self, t: float, fn, *args):
        with self._cv:
            heapq.heappush(self._heap, (t, next(self._seq), fn, args))
            self._cv.notify()

    def _note(self, ch: int, pitch: int, vel: int, dur_sec: float, t: float | None = None):
        if not 0 <= pitch <= 127:
            return
        vel = max(1, min(127, int(vel)))
        t = self.now() if t is None else t

        def on():
            k = (ch, pitch)
            g = self._gen.get(k, 0) + 1
            self._gen[k] = g
            if ch != DRUMS:
                self.synth.noteoff(ch, pitch)
            self.synth.noteon(ch, pitch, vel)
            self._at(t + dur_sec, off, g)

        def off(g):
            if self._gen.get((ch, pitch)) == g:
                self.synth.noteoff(ch, pitch)

        self._at(t, on)

    def process_until(self, t: float) -> float | None:
        """Esegue eventi e tick fino a t. Ritorna il prossimo istante utile."""
        with self._lock:
            if self.ens:
                self.ens.resync(t)
            while True:
                nxt_tick = self._tick_time(self.step)
                nxt_ev = self._heap[0][0] if self._heap else float("inf")
                if min(nxt_tick, nxt_ev) > t:
                    return min(nxt_tick, nxt_ev)
                if nxt_ev <= nxt_tick:
                    _, _, fn, args = heapq.heappop(self._heap)
                    try:
                        fn(*args)
                    except Exception as e:
                        print("engine event:", e)
                else:
                    self._tick(nxt_tick)

    def _loop(self):
        while self._running:
            nxt = self.process_until(self.now())
            with self._cv:
                wait = max(0.0, min(0.05, (nxt or 0) - self.now()))
                if wait > 0.0005:
                    self._cv.wait(wait)

    def stop(self):
        self._running = False
        self.stop_ensemble()
        self.all_off()
        try:
            self.synth.delete()
        except Exception:
            pass

    # ------------------------------------------------------------------ base
    def _start_base(self):
        self.base_active = True
        self.fade = 1.0
        resume = self._resume_rel
        self.reset_clock()
        if resume and not self.ens:
            self.prog_origin = -resume      # riprende il giro dalla battuta in cui si era fermato
        elif resume is not None and self.ens and self.ens.is_stage:
            # host: anche in Ensemble il giro riparte dalla battuta in cui si era fermato, e lo dice ai client
            self.prog_origin = self.step - resume
            self._resume_rel = None
            self.ens.send_plan()
        self._notify()

    def _tick(self, t: float):
        step = self.step
        self.step += 1
        if self.hold:
            return
        if self.ens:
            return self._tick_ensemble(step, t)
        if not (self.enabled and self.base_active and self.s.base_enabled):
            return
        # fade in modalità automatica
        if self.s.auto_base and t - self.last_key > self.s.idle_timeout:
            if self.s.ritardando:
                # rallentando e diminuendo fino alla fine della battuta (almeno tre quarti di battuta), poi il giro si ferma lì
                if self._rit is None:
                    rel = step - self.prog_origin
                    end = (rel // 16 + 1) * 16
                    if end - rel < 12:
                        end += 16
                    self._rit = (step, self._base_time(step), end - rel)
                s0, _, n = self._rit
                k = step - s0
                if k >= n:
                    self.t0 = self._base_time(step) - step * self.step_sec   # da qui in poi a tempo normale (base ferma)
                    self._rit = None
                    self._resume_rel = step - self.prog_origin             # inizio della battuta successiva
                    self._emit({"ev": "pause"})                            # la UI ferma il pentagramma su questa stanghetta
                    self.base_active = False
                    self.generator.reset()
                    self._notify()
                    return
                self.fade = 1 - k / n
            else:
                self.fade -= 1 / 48
                if self.fade <= 0:
                    self.base_active = False
                    self.generator.reset()
                    self._notify()
                    return
        self._key_logic(step, t)
        self._emit_tick(step, step - self.prog_origin)
        st = self.style
        ch, s_in, nxt = self.chord_at(step)
        for (chan, pitch, vel, dur) in st.backing(st, step, s_in, ch, nxt, self.rng):
            self._note(chan, pitch, vel * (0.4 + 0.6 * self.fade) if self.fade < 1 else vel,
                       dur * self.step_sec, t)

    def _tick_ensemble(self, step: int, t: float):
        self.ens.tick(step, t)
        if self.enabled and (self.base_active or not self.ens.plays_backing) and self.ens.paused_rel is None:
            self._emit_tick(step, step - self.prog_origin)
        if not (self.enabled and self.base_active and self.s.base_enabled and self.ens.plays_backing):
            return
        if t < self.now() - 0.1:            # tick in forte ritardo (salto del timeline): niente note
            return
        if self.s.auto_base and t - self.last_key > self.s.idle_timeout:
            self.fade -= 1 / 48
            if self.fade <= 0:
                self.base_active = False
                self.generator.reset()
                # nessuno suona: il giro si ferma (niente modulazioni) e riparte dalla battuta successiva
                rel = step - self.prog_origin
                self._resume_rel = ((rel // 16) + 1) * 16 % self.style.total_steps
                self._emit({"ev": "pause"})
                self.ens.send_plan()
                self._notify()
                return
        st = self.style
        ch, s_in, nxt = self.chord_at(step)
        rel = step - self.prog_origin
        for (chan, pitch, vel, dur) in st.backing(st, rel, s_in, ch, nxt, self.rng):
            self._note(chan, pitch, vel * (0.4 + 0.6 * self.fade) if self.fade < 1 else vel,
                       dur * self.step_sec, t)

    # ------------------------------------------------------------------ ensemble
    def start_ensemble(self, role: str, name: str):
        from .ensemble import Ensemble
        self.stop_ensemble()
        with self._lock:
            self.all_off()
            if role == "player":
                # sessione da client: stile, tonalità, tempo e modulazioni dell'host cambiano solo questa copia
                self._local_s = self.s
                self.s = replace(self.s)
            try:
                self.ens = Ensemble(self, role, name)
            except Exception:
                self._restore_local()
                raise
            self.base_active = False
            self._apply_sound()
            self.reset_clock()
            self.generator.reset()
        self._notify()
        return self.ens

    def stop_ensemble(self):
        ens = self.ens
        if not ens:
            return
        with self._lock:
            self.ens = None
            ens.close()
            self.all_off()
            self._restore_local()
            self.base_active = not self.s.auto_base and self.s.base_enabled
            self._apply_sound()
            self.reset_clock()
            self.generator.reset()
        self._notify()

    def _restore_local(self):
        """Fine della sessione da client: si torna alle preferenze locali, mai toccate dal piano dell'host."""
        if self._local_s is None:
            return
        self.s, self._local_s = self._local_s, None
        self.transpose = wrap_t(self.s.transpose)
        self.pivot = None
        self.pending_t = None
        self._mod_due = self._next_mod_time(self.now())

    def _on_key_ensemble(self, ev: KeyEvent):
        ens = self.ens
        now = self.now()
        self.last_key = now
        self.fade = 1.0
        if ens.is_stage and self.s.base_enabled and not self.base_active:
            self._start_base()
        pos = ens.clock.step_at(now)
        if self.s.quantize:
            q = round(pos)
            if q < pos - 0.25:
                q += 1
            when, step, frac = ens.clock.time_of_step(q), q, 0.0
        else:
            when, step, frac = now, int(math.floor(pos)), pos - math.floor(pos)
        st = self.style
        chord, s_in, nxt = self.chord_at(step)
        rel = step - self.prog_origin
        ctx = Context(st, chord, nxt, rel % 16 + frac, int(chord.bars * 16) - s_in - frac,
                      self.s.improv, self.step_sec, self.s.octaves, role=ens.my_role(), key_pull=self.s.key_pull, enter_wrap=self.s.enter_wrap)
        win = self.s.chord_window
        grouped = (win > 0 and ev.kind == "char" and self._grp
                   and ev.t - self._grp_t <= win and len(self._grp) < 4)
        try:
            if grouped:
                n = self.generator.harmonize(ev, ctx, self._grp, self._grp_x)
                notes = [n] if n else []
                self._grp += [x.pitch for x in notes]
            else:
                notes = self.generator.on_key(ev, ctx)
                if ev.kind == "char":
                    self._grp_t, self._grp_x = ev.t, ev.x
                    self._grp = [x.pitch for x in notes if x.delay == 0]
                else:
                    self._grp = []
        except Exception as e:
            print("generator:", e)
            notes = []
        self._emit_notes(notes, "you", ens.my_role())
        if notes and ens.on_local_notes(notes, max(when, now)):
            for n in notes:
                self._note(MELODY, n.pitch, n.vel, n.dur * self.step_sec, max(when, now) + n.delay * self.step_sec)

    def _emit(self, ev: dict):
        obs = self.observer
        if obs:
            try:
                obs(ev)
            except Exception as e:
                print("observer:", e)

    def _emit_tick(self, step: int, rel: int):
        """Battito e battuta per la UI (non tocca audio né generatori casuali)."""
        if not self.observer or rel % 4:
            return
        self._emit({"ev": "beat", "beat": (rel // 4) % 4, "bar": rel // 16,
                    # tempo effettivo di questo battito (media dei suoi 4 step, rallentando compreso)
                    "bpm": round(60 / (self.step_sec * sum(self._rit_factor(step + i) for i in range(4))), 2)})
        if rel % 16 == 0:
            ch, _, _ = self.chord_at(step)
            solo = None
            if self.ens and self.ens.baton:
                solo = self.ens.name_of(self.ens.baton)
            self._emit({"ev": "bar", "label": chord_label(ch, self.home_pc + self.transpose), "solo": solo, "bar": rel // 16})

    def _emit_notes(self, notes, who="you", role="solo"):
        if self.observer and notes:
            self._emit({"ev": "notes", "who": who, "role": role,
                        "notes": [[n.pitch, n.vel, round(n.dur * self.step_sec, 3), round(n.delay * self.step_sec, 3)] for n in notes]})

    def _notify(self):
        cb = self.on_state_change
        if cb:
            try:
                cb("playing" if (self.enabled and self.base_active) else ("idle" if self.enabled else "off"))
            except Exception:
                pass

    # ------------------------------------------------------------------ input
    def on_key(self, ev: KeyEvent):
        if not self.enabled:
            return
        if self.ens:
            with self._lock:
                return self._on_key_ensemble(ev)
        with self._lock:
            now = self.now()
            self.last_key = now
            self.fade = 1.0
            self._cancel_rit()
            if self.s.base_enabled and not self.base_active:
                self._start_base()
            # posizione corrente nel giro
            pos = (now - self.t0) / self.step_sec
            step = int(pos)
            st = self.style
            if self.s.quantize:
                q = round(pos)
                if q < pos - 0.25:
                    q += 1
                when = self.t0 + q * self.step_sec
                step = q
            else:
                when = now
            chord, s_in, nxt = self.chord_at(step)
            frac = 0.0 if self.s.quantize else pos - int(pos)
            ctx = Context(st, chord, nxt, step % 16 + frac,
                          int(chord.bars * 16) - s_in - frac, self.s.improv, self.step_sec, self.s.octaves, key_pull=self.s.key_pull, enter_wrap=self.s.enter_wrap)
            win = self.s.chord_window
            grouped = (win > 0 and ev.kind == "char" and self._grp
                       and ev.t - self._grp_t <= win and len(self._grp) < 4)
            try:
                if grouped:
                    n = self.generator.harmonize(ev, ctx, self._grp, self._grp_x)
                    notes = [n] if n else []
                    self._grp += [x.pitch for x in notes]
                else:
                    notes = self.generator.on_key(ev, ctx)
                    if ev.kind == "char":
                        self._grp_t, self._grp_x = ev.t, ev.x
                        self._grp = [x.pitch for x in notes if x.delay == 0]
                    else:
                        self._grp = []
            except Exception as e:
                print("generator:", e)
                notes = []
            self._emit_notes(notes)
            for n in notes:
                self._note(MELODY, n.pitch, n.vel, n.dur * self.step_sec, max(when, now) + n.delay * self.step_sec)

    # ------------------------------------------------------------------ offline
    def render(self, seconds: float, events: list[KeyEvent], block: int = 256):
        """Rendering offline (per test): ritorna array int16 stereo interleaved."""
        import numpy as np
        out = []
        evs = sorted(events, key=lambda e: e.t)
        i = 0
        total = int(seconds * self.samplerate)
        done = 0
        while done < total:
            t_end = self.vtime + block / self.samplerate
            while i < len(evs) and evs[i].t <= t_end:
                self.vtime = max(self.vtime, evs[i].t)
                self.process_until(self.vtime)
                self.on_key(evs[i])
                i += 1
            self.vtime = t_end
            self.process_until(self.vtime)
            out.append(self.synth.get_samples(block))
            done += block
        return np.concatenate(out)
