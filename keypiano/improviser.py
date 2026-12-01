"""Generatore di melodia a regole: traduce il modo di digitare in note, con improvvisazione."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .keys import KeyEvent
from .styles import Chord, Style


KEY_X_LO, KEY_X_HI = 0.04, 0.70
PIANO_LOWEST = 21   # La0: il tasto più grave di un pianoforte vero   # posizione orizzontale di Q e P (vedi keys.POS)


@dataclass
class Note:
    pitch: int
    vel: int
    dur: float          # in step da 1/16
    delay: float = 0.0  # in step da 1/16, rispetto all'istante del tasto


@dataclass
class Context:
    style: Style
    chord: Chord
    next_chord: Chord
    step: float          # posizione nella battuta 0..16 (frazionaria)
    steps_to_change: float
    improv: float        # 0..1
    step_sec: float = 0.15  # durata di uno step in secondi
    octaves: float = 2.0    # estensione della melodia
    role: str = "solo"      # ensemble: "solo" = improvvisa, "harmony" = solo note dell'accordo
    key_pull: float = 0.0   # opzionale: peso della posizione orizzontale del tasto (0 = algoritmo originale)
    enter_wrap: bool = False  # Invio ripetuti: la cadenza riparte dall'alto invece di scendere all'infinito

    @property
    def range(self) -> tuple[int, int]:
        """Registro della melodia: centrato su quello dello stile, ampio `octaves` ottave."""
        lo, hi = self.style.melody_range
        c = (lo + hi) / 2
        half = self.octaves * 6
        lo, hi = int(round(c - half)), int(round(c + half))
        # limiti del pianoforte (con un po' di margine): A0=21, C8=108
        if lo < 26:
            lo, hi = 26, hi + 26 - lo
        if hi > 106:
            lo, hi = max(26, lo - (hi - 106)), 106
        return lo, hi

    @property
    def strong(self) -> bool:
        """Vicino a un battito (anche leggermente in anticipo)."""
        b = self.step % 4
        return b < 0.75 or b > 3.4


class RuleImproviser:
    name = "Regole"

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.last: int | None = None
        self.last_t = 0.0
        self.direction = 1
        self.rate = 3.0          # tasti/secondo (media mobile)
        self.phrase: list[int] = []     # intervalli della frase corrente
        self.motif: list[int] = []      # ultimo motivo memorizzato
        self.motif_pos = -1
        self.dirty = False              # ultima nota fuori accordo
        self.center: float | None = None
        self.drift = 0.0

    # -------------------------------------------------------- helpers
    def _target(self, ev: KeyEvent, lo: int, hi: int) -> float:
        pos = 0.7 * ev.x + 0.3 * (1 - ev.row / 3)
        return lo + pos * (hi - lo)

    def _candidates(self, ctx: Context, lo: int, hi: int) -> list[int]:
        pcs = ctx.chord.scale_pcs
        return [p for p in range(lo, hi + 1) if p % 12 in pcs]

    def _closest_chord_tone(self, ctx: Context, p: int, below_ok=True) -> int:
        pcs = ctx.chord.tone_pcs
        best = min((q for q in range(p - 6, p + 7) if q % 12 in pcs and (below_ok or q >= p)),
                   key=lambda q: (abs(q - p), q))
        return best

    def _pick(self, ev: KeyEvent, ctx: Context, strong: bool) -> int:
        lo, hi = ctx.range
        raw = self._target(ev, lo, hi)
        # la zona si sposta gradualmente verso la posizione del tasto
        k = min(0.6, 0.25 + 0.06 * ctx.octaves)
        self.center = raw if self.center is None else (1 - k) * self.center + k * raw
        # deriva lenta del registro (random walk che torna verso il centro), ampia quanto l'estensione
        amp = max(0.0, (ctx.octaves - 1) * 6)
        self.drift += self.rng.gauss(0, 0.4 + 0.35 * ctx.octaves) - 0.025 * self.drift
        self.drift = max(-amp, min(amp, self.drift))
        target = max(lo, min(hi, self.center + self.drift))
        last = self.last if self.last is not None else int(round(target))
        span = 12 if self.rng.random() < 0.1 + 0.2 * ctx.improv else 7
        if abs(target - last) > 9:          # zona lontana: permetti di raggiungerla con un salto
            span = max(span, int(abs(target - last) * 0.8))
        pull = ctx.key_pull
        if pull > 0:
            # posizione orizzontale del tasto, senza inerzia né deriva: sinistra = grave, destra = acuto.
            # Normalizzata sulla zona delle lettere (Q≈0,04 … P≈0,70), così da Q a P si copre tutta l'estensione;
            # la punteggiatura più a destra resta sull'acuto massimo.
            kx = min(1.0, max(0.0, (ev.x - KEY_X_LO) / (KEY_X_HI - KEY_X_LO)))
            key_x = lo + kx * (hi - lo)
            # anche la zona "lenta" del tasto converge verso la posizione, così le due attrazioni non si contraddicono
            target = (1 - pull) * target + pull * key_x
            if abs(key_x - last) > 9:
                span = max(span, int(abs(key_x - last) * 0.8 * pull))
        cands = [c for c in self._candidates(ctx, lo, hi) if abs(c - last) <= span] \
            or self._candidates(ctx, lo, hi)
        tones = ctx.chord.tone_pcs
        strict = ctx.style.strict
        last_ok = last % 12 in tones
        T = 0.45 + 1.3 * ctx.improv            # temperatura
        leap_prob = 0.04 + 0.18 * ctx.improv

        # motivo: ripete il profilo intervallare dell'ultima frase (variato)
        if self.motif_pos >= 0 and self.motif_pos < len(self.motif):
            iv = self.motif[self.motif_pos]
            self.motif_pos += 1
            if self.rng.random() < 0.25 * ctx.improv:
                iv += self.rng.choice((-2, -1, 1, 2))
            want = last + iv
            pool = cands
            if strong and ctx.style.strict >= 0.5:
                pool = [c for c in cands if c % 12 in tones] or cands
            return min(pool, key=lambda c: (abs(c - want), self.rng.random()))
        self.motif_pos = -1

        weights = []
        for c in cands:
            d = c - last
            ad = abs(d)
            if ad == 0:
                w = 0.35
            elif ad <= 2:
                w = 1.0
            elif ad <= 4:
                w = 0.65
            elif ad <= 7:
                w = 0.25
            elif ad == 12:
                w = 0.12
            else:
                w = 0.05
            if ad > 4 and self.rng.random() < leap_prob:
                w *= 4
            # attrazione verso la zona del tasto premuto
            w *= math.exp(-abs(c - target) / (4 + 5 * ctx.improv))
            if pull > 0:
                w *= math.exp(-pull * abs(c - key_x) / max(3.0, (hi - lo) / 6))
            # note dell'accordo, soprattutto sui tempi forti
            if c % 12 in tones:
                w *= 2.6 if strong else 1.5
                # risoluzione per grado congiunto dopo una nota di tensione
                if not last_ok and ad <= 2:
                    w *= 1 + 4 * strict
            elif strong:
                w *= 1 - 0.99 * strict
            elif ad <= 2 and last_ok:
                w *= 1 - 0.6 * strict      # nota di passaggio/volta: ammessa
            else:
                w *= 1 - 0.95 * strict
            # inerzia della direzione
            if d * self.direction > 0:
                w *= 1.35
            weights.append(w ** (1 / T))
        p = self.rng.choices(cands, weights)[0]

        # nota di passaggio cromatica occasionale
        if self.rng.random() < 0.08 * ctx.improv * (1 - strict) and not strong:
            p += self.rng.choice((-1, 1))
        return p

    # -------------------------------------------------------- API
    def reset(self):
        self.last = None
        self.center = None
        self.phrase.clear()
        self.motif_pos = -1

    def on_key(self, ev: KeyEvent, ctx: Context) -> list[Note]:
        dt = ev.t - self.last_t if self.last_t else 2.0
        self.last_t = ev.t
        if dt < 2.0:
            self.rate = 0.75 * self.rate + 0.25 * (1 / max(dt, 0.04))
        new_phrase = dt > 1.4
        if new_phrase:
            self._end_phrase()

        if ctx.role == "harmony":
            return self._accompany(ev, ctx)

        strong = ctx.strong
        speed = min(1.0, self.rate / 9)
        base_vel = int(52 + 34 * speed + self.rng.randint(-7, 7) + (6 if strong else 0))
        # durata: digitazione lenta -> note lunghe e legate
        dur = max(1.0, min(8.0, 1.5 / max(self.rate, 0.8) / ctx.step_sec))
        lo, hi = ctx.range

        if ev.kind == "space":
            notes: list[Note] = []
            # respiro; se l'ultima nota era tensione, la risolve
            if self.last is not None and (self.dirty or self.rng.random() < 0.3 * ctx.improv):
                p = self._closest_chord_tone(ctx, self.last)
                notes.append(Note(p, max(35, base_vel - 15), dur * 1.5))
                self._commit(p, ctx)
            if self.rng.random() < 0.15:
                self._end_phrase()
            return self.fit(notes, ctx)

        if ev.kind == "enter":
            # cadenza: arpeggio discendente fino a una nota dell'accordo
            top = self.last if self.last is not None else int(self._target(ev, lo, hi))
            # tanti Invio di fila scendono ogni volta, anche sotto l'estensione scelta, fino al La0 (il tasto più
            # grave del pianoforte); prima di andare oltre la cadenza riparte dall'alto
            if ctx.enter_wrap and top - 12 < PIANO_LOWEST:
                top = hi
            tones = sorted({q for q in range(top - 12, top + 1) if q % 12 in ctx.chord.tone_pcs}, reverse=True)
            n = self.rng.choice((2, 3, 3, 4))
            arp = tones[:n] if len(tones) >= n else tones
            notes = [Note(p, max(30, base_vel - 8 * i), 3 if i < len(arp) - 1 else 10, delay=i * 1.0)
                     for i, p in enumerate(arp)]
            if arp:
                self._commit(arp[-1], ctx)
            self._end_phrase()
            return self.fit(notes, ctx)

        if ev.kind == "backspace":
            if self.last is None:
                return []
            below = [q for q in range(self.last - 3, self.last) if q % 12 in ctx.chord.scale_pcs]
            if ctx.style.strict >= 0.5 and ctx.strong:
                below = [q for q in range(self.last - 5, self.last) if q % 12 in ctx.chord.tone_pcs] or below
            p = max(lo, below[-1] if below else self.last - 1)
            self.direction = -1
            self._commit(p, ctx)
            return [Note(p, max(30, base_vel - 18), 1.5)]

        if ev.kind == "tab":
            p = self._closest_chord_tone(ctx, int(self._target(ev, lo, hi)))
            self._commit(p, ctx)
            return [Note(p, base_vel, dur), Note(p + 12, base_vel - 10, dur, delay=0.5)]

        # carattere
        if new_phrase and self.motif and self.rng.random() < 0.25 + 0.2 * (1 - ctx.improv):
            self.motif_pos = 0
        p = self._pick(ev, ctx, strong)
        p = max(lo - 2, min(hi + 2, p))
        notes = [Note(p, base_vel, dur)]
        # maiuscola = accento + bicordo (terza/sesta sotto, in scala)
        if ev.shift:
            notes[0].vel = min(120, base_vel + 18)
            below = [q for q in range(p - 9, p - 2) if q % 12 in ctx.chord.tone_pcs]
            if below:
                notes.append(Note(self.rng.choice(below), base_vel, dur))
        # ornamento occasionale quando si scrive lentamente
        elif self.rate < 3 and self.rng.random() < 0.12 * ctx.improv * (1 - 0.6 * ctx.style.strict):
            up = [q for q in (p + 1, p + 2) if q % 12 in ctx.chord.scale_pcs] or [p + 2]
            notes.insert(0, Note(up[0], base_vel - 15, 0.5))
            notes[1].delay = 0.5
        self._commit(p, ctx)
        return self.fit(notes, ctx)

    def _accompany(self, ev: KeyEvent, ctx: Context) -> list[Note]:
        """Ensemble, senza testimone: solo note dell'accordo, piano e legate, in un registro sotto il solista.
        L'ampiezza segue «Estensione melodia» (almeno ±10 semitoni, a 4 ottave circa ±18) e, scrivendo con calma,
        ogni tasto apre un arpeggio di tre note che sale o scende alternando, largo fino a un'ottava e mezza."""
        lo, hi = ctx.range
        c = (lo + hi) / 2 - 9                         # sotto il solista
        half = max(10, int(round(ctx.octaves * 4.5)))
        alo, ahi = max(28, int(c - half)), int(c + half)
        tones = ctx.chord.tone_pcs
        cands = [p for p in range(alo, ahi + 1) if p % 12 in tones]
        speed = min(1.0, self.rate / 9)
        vel = int(40 + 22 * speed + self.rng.randint(-4, 4))
        dur = max(3.0, min(12.0, 2.2 / max(self.rate, 0.8) / ctx.step_sec))
        if ev.kind in ("space", "backspace") or not cands:
            return []
        target = alo + (0.7 * ev.x + 0.3 * (1 - ev.row / 3)) * (ahi - alo)
        last = self.last if self.last is not None and alo - 4 <= self.last <= ahi + 4 else None
        # condotta delle voci: vicino alla nota precedente, attratto dalla zona del tasto
        def cost(p):
            return abs(p - target) * 0.6 + (abs(p - last) * 0.5 if last is not None else 0) + self.rng.random() * 2
        p = min(cands, key=cost)
        self.last = p
        if ev.kind == "enter":                         # accordo pieno e aperto, morbido
            chord = sorted({min(cands, key=lambda q: abs(q - (p + k))) for k in (-12, -5, 0, 4, 9)})
            return self.fit([Note(q, vel - 6, dur * 1.5, delay=0.5 * i) for i, q in enumerate(chord)], ctx)
        notes = [Note(p, vel, dur)]
        if ev.shift or ev.kind == "tab":
            below = [q for q in cands if p - 12 <= q <= p - 3]
            if below:
                notes.append(Note(below[0], vel - 6, dur))
        elif self.rate < 4:
            # arpeggio: altre due note dell'accordo nella direzione corrente, a distanza di una terza-sesta ciascuna
            self.arp_up = not getattr(self, "arp_up", False)
            step = 1 if self.arp_up else -1
            q = p
            for k in (1, 2):
                nxt = [r for r in cands if 3 <= (r - q) * step <= 9]
                if not nxt:
                    break
                q = min(nxt, key=lambda r: abs(r - q)) if self.rng.random() < .6 else max(nxt, key=lambda r: abs(r - q))
                notes.append(Note(q, vel - 4 * k, max(2.0, dur - k), delay=1.0 * k))
        return self.fit(notes, ctx)

    def harmonize(self, ev: KeyEvent, ctx: Context, sounding: list[int], first_x: float) -> Note | None:
        """Tasto premuto insieme ad altri: aggiunge una nota dell'accordo sopra o sotto."""
        if not sounding:
            return None
        lo, hi = ctx.range
        pcs = ctx.chord.tone_pcs
        above = ev.x > first_x
        ref = max(sounding) if above else min(sounding)
        rng_ = range(ref + 3, min(hi + 7, ref + 10)) if above else range(max(lo - 19, ref - 9), ref - 2)
        opts = [q for q in rng_ if q % 12 in pcs and all(abs(q - s) >= 3 for s in sounding)]
        if not opts:
            return None
        q = min(opts, key=lambda q: abs(q - ref)) if self.rng.random() > 0.25 * ctx.improv else self.rng.choice(opts)
        speed = min(1.0, self.rate / 9)
        vel = int(48 + 30 * speed + self.rng.randint(-5, 5))
        dur = max(2.0, min(10.0, 2.0 / max(self.rate, 0.8) / ctx.step_sec))
        return self.fit([Note(q, vel, dur)], ctx)[0]

    @staticmethod
    def fit(notes: list[Note], ctx: Context) -> list[Note]:
        """Tronca al cambio d'accordo le note che non appartengono al successivo."""
        if ctx.style.strict <= 0:
            return notes
        nxt = ctx.next_chord.tone_pcs
        for n in notes:
            left = ctx.steps_to_change - n.delay
            if n.dur > left > 0 and n.pitch % 12 not in nxt:
                n.dur = max(0.75, left)
        return notes

    def _commit(self, p: int, ctx: Context):
        if self.last is not None:
            d = p - self.last
            if d:
                self.direction = 1 if d > 0 else -1
            self.phrase.append(d)
        lo, hi = ctx.range
        if p > hi - 3:
            self.direction = -1
        elif p < lo + 3:
            self.direction = 1
        self.dirty = p % 12 not in ctx.chord.tone_pcs
        self.last = p

    def _end_phrase(self):
        if 3 <= len(self.phrase):
            self.motif = self.phrase[:8]
        self.phrase = []
        self.motif_pos = -1
