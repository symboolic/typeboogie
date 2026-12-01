"""Modalità collaborativa: l'HOST suona tutto (base + note di tutti), i CLIENT inviano note.
(Nel codice e nel protocollo i ruoli restano "stage" = host e "player" = client.)

- Tempo condiviso: Ableton Link (fase di sessione, vedi clock.py).
- Armonia: decisa solo dall'host e inviata ai client a ogni battuta (e a ogni cambio), con le
  modulazioni decise una battuta prima così arrivano in tempo.
- Testimone: un solo solista alla volta improvvisa; il turno ruota fra chi sta scrivendo ogni
  `turn_bars` battute, o subito se il solista smette. Gli altri suonano solo note dell'accordo.
- Ogni client ha un timbro proprio; l'host gli assegna un canale MIDI.
"""
from __future__ import annotations

import hashlib
import math

from .clock import LinkClock, ceil_step, from_phase, to_phase
from .net import Net, Peer
from .styles import AUTO_INSTRUMENTS, INSTRUMENTS, STYLES

ACTIVE_SEC = 3.0          # chi ha suonato negli ultimi N secondi "sta scrivendo"
LATE_DROP_SEC = 0.30      # note che arrivano più in ritardo di così vengono scartate
FIRST_PEER_CH = 16        # canali dei client sull'host (0..15 restano a melodia/base/batteria)
EARLY_DROP_STEPS = 32     # note annunciate più di 2 battute nel futuro: scartate (nessun accumulo di lavoro)
PEER_NOTE_RATE = 60.0     # note al secondo per client (secchiello di gettoni) …
PEER_NOTE_BURST = 120.0   # … con una raffica massima
MAX_REMOTE_PENDING = 2048 # note remote in attesa, in tutto
UI_REMOTE_NOTES_PER_SEC = 200  # eventi «notes» remoti verso il pannello
REQUEST_COOLDOWN_SEC = 120.0   # richieste di un client all'host (stile, tonalità, tempo, modulazioni): una ogni 2 minuti
REQUEST_GLOBAL_SEC = 10.0      # e, fra tutti i client, al massimo una ogni 10 secondi
REQUEST_TOAST_SEC = 30.0       # avvisi delle richieste ignorate: al massimo uno ogni 30 secondi


def auto_instrument(pid: str) -> str:
    h = int(hashlib.sha1(pid.encode()).hexdigest(), 16)
    return AUTO_INSTRUMENTS[h % len(AUTO_INSTRUMENTS)]


class Ensemble:
    def __init__(self, engine, role: str, name: str):
        assert role in ("stage", "player")
        self.e = engine
        self.role = role
        self.clock = LinkClock(engine.style.bpm * engine.s.tempo_scale)
        # la rete parte solo a oggetto pronto: un hello o un piano arrivati subito non trovano campi mancanti
        try:
            self.net = Net(name, role, self._on_msg, autostart=False)
        except Exception:
            self.clock.close()
            raise
        self.instr = ""
        self.set_instrument(engine.s.instrument)
        self.baton: str | None = None
        self.turn_start = 0
        self.activity: dict[str, float] = {}
        self.peer_ch: dict[str, tuple[int, str]] = {}
        self.has_plan = role == "stage"
        self.paused_rel: int | None = None      # client: l'host ha fermato il giro su questa battuta (dal suo piano)
        self.stats = {"rx": 0, "late": 0, "max_late_ms": 0.0, "dropped": 0}
        self._sent_plan_step = None
        self._buckets: dict[str, tuple[float, float]] = {}   # peer -> (gettoni, istante)
        self._ch_epoch: dict[int, int] = {}                  # canale -> generazione: le note in coda di un peer uscito non suonano
        self._pending = 0
        self._closed = False
        self._pool_warned = False
        self._ui_window = (0.0, 0)
        self._req_at: dict[str, float] = {}                   # client -> istante dell'ultima richiesta accettata
        self.net.on_expire = self._peers_gone
        try:
            self.net.start()
        except Exception:
            self.net.close()
            self.clock.close()
            raise

    # ------------------------------------------------------------ identità
    @property
    def is_stage(self) -> bool:
        return self.role == "stage"

    @property
    def my_id(self) -> str:
        return self.net.id

    def set_instrument(self, key: str):
        if self.role == "stage":
            self.instr = key if key in INSTRUMENTS else ""
        else:
            self.instr = key if key in INSTRUMENTS else auto_instrument(self.net.id)
        self.net.instr = self.instr

    def my_role(self) -> str:
        return "solo" if self.baton in (None, self.my_id) else "harmony"

    @property
    def plays_backing(self) -> bool:
        return self.is_stage

    def status(self) -> dict:
        peers = self.net.alive()
        stage = self.net.stage() if not self.is_stage else None
        return {"role": self.role, "peers": peers, "stage": stage, "baton": self.baton,
                "me": self.my_id, "solo": self.my_role() == "solo", "has_plan": self.has_plan,
                "link_peers": self.clock.peers, "stats": dict(self.stats)}

    def name_of(self, pid: str | None) -> str:
        if pid is None:
            return "—"
        if pid == self.my_id:
            return self.net.name
        p = self.net.peers.get(pid)
        return p.name if p else "?"

    # ------------------------------------------------------------ clock / armonia (chiamati dall'engine)
    def reset_clock(self):
        e = self.e
        now = e.now()
        if self.is_stage:
            e.step = 0 if self.clock.reset() else ceil_step(self.clock.step_at(now))
            e.prog_origin = e.step
            if e.pivot:
                e._set_transpose(e.pivot[2])
                e.pivot = None
            if e.pending_t is not None:
                e._set_transpose(e.pending_t)
                e.pending_t = None
            self.send_plan()
        else:
            e.step = ceil_step(self.clock.step_at(now))

    def resync(self, t: float):
        """Se il timeline Link salta (peer che entra, cambio tempo), riallinea il prossimo tick."""
        cur = self.clock.step_at(t)
        if abs(self.e.step - cur) > 8:
            self.e.step = ceil_step(cur)

    def tick(self, step: int, t: float):
        """A ogni sedicesimo: chiude le modulazioni; sull'host decide armonia e testimone a inizio battuta."""
        e = self.e
        if e.pivot and step >= e.pivot[0] + 16:
            e._set_transpose(e.pivot[2])
            e.prog_origin = e.pivot[0] + 16
            e.pivot = None
            e.generator.reset()
        if not self.is_stage or (step - e.prog_origin) % 16:
            return
        if not e.base_active:                    # nessuno suona: armonia ferma, niente modulazioni né cambi di testimone
            return
        st = e.style
        if not e.pivot:
            nb = step + 16                       # si decide per la battuta successiva
            if e.pending_t is not None:
                if e.pending_t != e.transpose:
                    e._start_pivot(nb, e.pending_t)
                e.pending_t = None
            elif (nb - e.prog_origin) % st.total_steps == st.total_steps - 16 and t >= e._mod_due:
                from .engine import MOD_MOVES
                moves = list(MOD_MOVES)
                mv = e.rng.choices(moves, [MOD_MOVES[m] for m in moves])[0]
                e._start_pivot(nb, e.transpose + mv)
                e._mod_due = e._next_mod_time(t)
        self._baton_logic(step, t)
        self.send_plan()

    def _active(self, t: float) -> list[str]:
        alive = {p.id for p in self.net.alive()} | {self.my_id}
        return sorted(pid for pid, last in self.activity.items() if t - last < ACTIVE_SEC and pid in alive)

    def _baton_logic(self, step: int, t: float):
        active = self._active(t)
        if not active:
            return
        old = self.baton
        if self.baton not in active:
            self.baton = self._next_after(self.baton, active)
            self.turn_start = step
        elif len(active) > 1 and step - self.turn_start >= self.e.s.turn_bars * 16:
            self.baton = self._next_after(self.baton, active)
            self.turn_start = step
        if self.baton != old:
            print(f"ensemble: testimone a {self.name_of(self.baton)}", flush=True)

    @staticmethod
    def _next_after(cur: str | None, active: list[str]) -> str:
        if cur is None:
            return active[0]
        later = [a for a in active if a > cur]
        return later[0] if later else active[0]

    def _touch(self, pid: str, t: float):
        self.activity[pid] = t
        if self.is_stage and self.baton is None:
            self.baton = pid
            self.turn_start = self.e.step
            print(f"ensemble: testimone a {self.name_of(pid)}", flush=True)
            self.send_plan()

    # ------------------------------------------------------------ piano armonico
    def plan(self) -> dict:
        e = self.e
        total = e.style.total_steps
        cur = e.step
        o = e.prog_origin
        o += total * math.floor((cur - o) / total)     # copia più recente: resta vicina a "adesso"
        paused = None if e.base_active else (e._resume_rel or 0) % total   # giro fermo: battuta da cui riprenderà
        return {"style": e.s.style, "t": e.transpose, "origin": to_phase(o), "paused": paused,
                "name": self.net.name,   # un client che riceve solo il piano (multicast bloccato) conosce l'host
                "pivot": [to_phase(e.pivot[0]), e.pivot[2]] if e.pivot else None,
                "baton": self.baton, "ts": e.s.tempo_scale, "mod": e.s.modulation}

    def send_plan(self, to: Peer | None = None):
        if not self.is_stage:
            return
        p = self.plan()
        for peer in ([to] if to else self.net.players()):
            self.net.send_to(peer, "plan", **p)

    def _apply_plan(self, m: dict):
        e = self.e
        with e._lock:
            if self._closed or e.ens is not self:
                return                             # sessione già chiusa: il piano non tocca le preferenze locali
            ref = self.clock.step_at(e.now())
            if m["style"] != e.s.style and m["style"] in STYLES:
                e.s.style = m["style"]
                e._apply_sound()
                e.generator.reset()
            e.transpose = m["t"]
            e.s.transpose = m["t"]
            e.prog_origin = int(round(from_phase(m["origin"], ref)))
            was, self.paused_rel = self.paused_rel, m.get("paused")
            if m.get("pivot"):
                p0 = int(round(from_phase(m["pivot"][0], ref)))
                e._start_pivot(p0, m["pivot"][1])
            else:
                e.pivot = None
            e.s.tempo_scale = m.get("ts", e.s.tempo_scale)
            e.s.modulation = m.get("mod", e.s.modulation)
            self.baton = m.get("baton")
            self.has_plan = True
        if was is None and self.paused_rel is not None:
            e._emit({"ev": "pause"})             # l'host ha fermato il giro: anche qui il pentagramma si ferma sulla stanghetta
        if was != self.paused_rel:
            e._notify()

    # ------------------------------------------------------------ note
    def on_local_notes(self, notes, when: float) -> bool:
        """Note generate qui. Ritorna True se vanno suonate anche in locale."""
        e = self.e
        now = e.now()
        self._touch(self.my_id, now)
        if self.is_stage:
            return True
        stage = self.net.stage()
        if stage:
            s0 = self.clock.step_at(when)
            for n in notes:
                self.net.send_to(stage, "note", sp=round(to_phase(s0 + n.delay), 4),
                                 p=n.pitch, v=n.vel, d=round(n.dur, 3))
        return e.s.local_monitor

    def _peer_channel(self, peer: Peer) -> int:
        instr = peer.instr if peer.instr in INSTRUMENTS else auto_instrument(peer.id)
        cur = self.peer_ch.get(peer.id)
        if cur and cur[1] == instr:
            return cur[0]
        e = self.e
        used = {c for c, _ in self.peer_ch.values()}
        ch = cur[0] if cur else next((c for c in range(FIRST_PEER_CH, 256) if c not in used), None)
        if ch is None:
            if not self._pool_warned:
                self._pool_warned = True
                print("ensemble: canali per i client esauriti, note scartate", flush=True)
            return None
        _, bank, preset = INSTRUMENTS[instr]
        with e._lock:
            e.synth.all_notes_off(ch)          # canale riusato: niente note rimaste da un peer precedente
            e.synth.program_select(ch, e.sfid, bank, preset)
            e.synth.cc(ch, 7, e.s.others_volume)
            e.synth.cc(ch, 91, e.style.melody_reverb)
        self.peer_ch[peer.id] = (ch, instr)
        return ch

    def apply_volumes(self):
        e = self.e
        for ch, _ in self.peer_ch.values():
            e.synth.cc(ch, 7, e.s.others_volume)

    def _take_token(self, pid: str, now: float) -> bool:
        tokens, t0 = self._buckets.get(pid, (PEER_NOTE_BURST, now))
        tokens = min(PEER_NOTE_BURST, tokens + (now - t0) * PEER_NOTE_RATE)
        if tokens < 1:
            self._buckets[pid] = (tokens, now)
            return False
        self._buckets[pid] = (tokens - 1, now)
        return True

    def _ui_allowed(self, now: float) -> bool:
        t0, n = self._ui_window
        if now - t0 >= 1.0:
            self._ui_window = (now, 1)
            return True
        if n >= UI_REMOTE_NOTES_PER_SEC:
            return False
        self._ui_window = (t0, n + 1)
        return True

    def _schedule_remote(self, ch: int, pitch: int, vel: int, dur: float, t: float):
        """Nota di un client: in coda con la generazione del suo canale, così un peer uscito non suona più."""
        e = self.e
        epoch = self._ch_epoch.get(ch, 0)
        self._pending += 1

        def play():
            self._pending -= 1
            if not self._closed and self._ch_epoch.get(ch, 0) == epoch:
                e._note(ch, pitch, vel, dur)
        e._at(t, play)

    def _peers_gone(self, ids: list[str]):
        """Peer scaduti: si liberano canale, attività e limiti; le loro note in coda non suonano."""
        e = self.e
        with e._lock:
            for pid in ids:
                self.activity.pop(pid, None)
                self._buckets.pop(pid, None)
                cur = self.peer_ch.pop(pid, None)
                if cur:
                    ch = cur[0]
                    self._ch_epoch[ch] = self._ch_epoch.get(ch, 0) + 1
                    e.synth.all_notes_off(ch)

    def _remote_note(self, m: dict, peer: Peer):
        e = self.e
        now = e.now()
        with e._lock:
            if not e.enabled:
                return
            # prima i controlli (tempo, ritmo, coda), poi lo stato: una nota scartata non avvia nulla
            s_local = from_phase(float(m["sp"]), self.clock.step_at(now))
            t_note = self.clock.time_of_step(s_local)
            late = now - t_note
            self.stats["rx"] += 1
            if late > LATE_DROP_SEC:
                self.stats["late"] += 1
                self.stats["max_late_ms"] = max(self.stats["max_late_ms"], late * 1000)
                return
            if -late > EARLY_DROP_STEPS * e.step_sec or self._pending >= MAX_REMOTE_PENDING \
                    or not self._take_token(peer.id, now):
                self.stats["dropped"] += 1
                return
            self.stats["max_late_ms"] = max(self.stats["max_late_ms"], late * 1000)
            ch = self._peer_channel(peer)
            if ch is None:
                self.stats["dropped"] += 1
                return
            self._touch(peer.id, now)
            e.last_key = now
            e.fade = 1.0
            if e.s.base_enabled and not e.base_active:
                e._start_base()
            dur = min(float(m["d"]) * e.step_sec, 8.0)
            self._schedule_remote(ch, int(m["p"]), int(m["v"]), dur, max(now, t_note))
            if e.observer and self._ui_allowed(now):
                e._emit({"ev": "notes", "who": peer.name, "wid": peer.id,
                         "role": "solo" if self.baton == peer.id else "harmony",
                         "notes": [[int(m["p"]), int(m["v"]), round(dur, 3), round(max(0.0, t_note - now), 3)]]})

    # ------------------------------------------------------------ messaggi
    def _on_msg(self, m: dict, peer: Peer | None):
        kind = m.get("type")
        if peer is None:
            return
        if kind == "hello":
            if self.is_stage and peer.role != "stage" and not getattr(peer, "_greeted", False):
                peer._greeted = True
                self.send_plan(peer)
        elif kind == "note" and self.is_stage:
            self._remote_note(m, peer)
        elif kind == "plan" and not self.is_stage:
            st = self.net.stage()
            if st is not None and st.id == peer.id:
                self._apply_plan(m)
        elif kind == "req" and self.is_stage:
            if self._admit_request(peer):
                self._request(m.get("what"), m.get("value"))

    def _admit_request(self, peer: Peer) -> bool:
        """Una richiesta per client ogni 2 minuti, una ogni 10 s in tutto; controllo e registrazione atomici."""
        e = self.e
        with e._lock:
            now = e.now()
            for pid in [p for p, t in self._req_at.items() if p != "*" and now - t >= REQUEST_COOLDOWN_SEC]:
                del self._req_at[pid]                 # voci scadute: niente crescita senza limite
            last, last_any = self._req_at.get(peer.id), self._req_at.get("*")
            if (last is not None and now - last < REQUEST_COOLDOWN_SEC) or \
                    (last_any is not None and now - last_any < REQUEST_GLOBAL_SEC):
                if now - getattr(self, "_req_toast_at", -1e9) >= REQUEST_TOAST_SEC:
                    self._req_toast_at = now
                    e._emit({"ev": "toast", "key": "Richiesta di {name} ignorata: al massimo una ogni 2 minuti.",
                             "vars": {"name": peer.name}})
                return False
            self._req_at[peer.id] = self._req_at["*"] = now
            return True

    def _request(self, what: str, value):
        """Richieste dei client (stile, tonalità, modulazioni, tempo): le applica l'host."""
        e = self.e
        if what == "style" and value in STYLES:
            e.set_style(value)
        elif what == "key":
            e.request_key(int(value))
        elif what == "mod":
            e.set_modulation(float(value))
        elif what == "tempo":
            e.s.tempo_scale = float(value)
            self.clock.set_bpm(e.style.bpm * e.s.tempo_scale)
        if self.on_change:
            self.on_change()
        self.send_plan()

    on_change = None

    def request(self, what: str, value):
        """Dal menu di un client: chiede all'host."""
        st = self.net.stage()
        if st:
            self.net.send_to(st, "req", what=what, value=value)

    def close(self):
        self._closed = True                  # le note remote ancora in coda non suonano più
        self.net.close()
        self.clock.close()
        for ch, _ in self.peer_ch.values():
            try:
                self.e.synth.all_notes_off(ch)
            except Exception:
                pass
