"""Orologi musicali: locale (solo) o Ableton Link (ensemble in LAN).

Gli step sono sedicesimi. Con Link i valori assoluti dei beat NON sono condivisi fra i peer:
è condivisa solo la fase rispetto al quantum. Per questo in rete gli istanti viaggiano come
"fase di sessione" (step modulo SESSION_STEPS) e ogni nodo li riconverte nel proprio timeline.
"""
from __future__ import annotations

import math
import time

QUANTUM = 256.0                    # beat (64 battute): finestra di univocità per la fase
SESSION_STEPS = int(QUANTUM * 4)   # 1024 sedicesimi


class LocalClock:
    shared = False

    def __init__(self, now_fn, bpm: float):
        self.now = now_fn
        self.bpm = bpm
        self.t0 = now_fn()

    @property
    def step_sec(self) -> float:
        return 60.0 / self.bpm / 4

    def time_of_step(self, step: float) -> float:
        return self.t0 + step * self.step_sec

    def step_at(self, t: float) -> float:
        return (t - self.t0) / self.step_sec

    def set_bpm(self, bpm: float):
        if abs(bpm - self.bpm) < 1e-6:
            return
        now = self.now()
        s = self.step_at(now)
        self.bpm = bpm
        self.t0 = now - s * self.step_sec

    def reset(self) -> bool:
        self.t0 = self.now()
        return True

    @property
    def peers(self) -> int:
        return 0

    def close(self):
        pass


class LinkClock:
    """Timeline condiviso via Ableton Link. Il clock host di Link coincide con perf_counter su macOS."""
    shared = True

    def __init__(self, bpm: float):
        import link
        self.link = link.Link(bpm)
        self.link.enabled = True
        self._off = time.perf_counter() - self.link.clock().micros() / 1e6   # ~0 su macOS

    def _us(self, t: float) -> int:
        return int((t - self._off) * 1e6)

    def _state(self):
        return self.link.captureAppSessionState()

    @property
    def bpm(self) -> float:
        return self._state().tempo()

    @property
    def step_sec(self) -> float:
        return 60.0 / self.bpm / 4

    def time_of_step(self, step: float) -> float:
        return self._state().timeAtBeat(step / 4.0, QUANTUM) / 1e6 + self._off

    def step_at(self, t: float) -> float:
        return self._state().beatAtTime(self._us(t), QUANTUM) * 4.0

    def set_bpm(self, bpm: float):
        st = self._state()
        if abs(st.tempo() - bpm) > 1e-3:
            st.setTempo(bpm, self._us(time.perf_counter()))
            self.link.commitAppSessionState(st)

    def reset(self) -> bool:
        """Da soli si può far ripartire il timeline da zero; in sessione no."""
        if self.peers:
            return False
        st = self._state()
        st.forceBeatAtTime(0.0, self._us(time.perf_counter()), QUANTUM)
        self.link.commitAppSessionState(st)
        return True

    @property
    def peers(self) -> int:
        return self.link.numPeers()

    def close(self):
        self.link.enabled = False


def to_phase(step: float) -> float:
    return step % SESSION_STEPS


def from_phase(phase: float, ref_step: float) -> float:
    """Riporta una fase di sessione nel timeline locale, scegliendo la copia più vicina a ref_step."""
    return phase + SESSION_STEPS * round((ref_step - phase) / SESSION_STEPS)


def ceil_step(x: float) -> int:
    return int(math.ceil(x - 1e-9))
