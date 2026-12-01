"""Stili musicali: giro armonico, scale, strumenti e pattern della base."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

# Ruoli -> canale MIDI
MELODY, COMP, BASS, PAD, DRUMS = 0, 1, 2, 3, 9

# Intervalli (semitoni dalla fondamentale)
MAJ7 = (0, 4, 7, 11)
DOM7 = (0, 4, 7, 10)
MIN7 = (0, 3, 7, 10)
MAJ = (0, 4, 7)
MIN = (0, 3, 7)
SUS = (0, 5, 7, 10)

IONIAN = (0, 2, 4, 5, 7, 9, 11)
LYDIAN = (0, 2, 4, 6, 7, 9, 11)
DORIAN = (0, 2, 3, 5, 7, 9, 10)
AEOLIAN = (0, 2, 3, 5, 7, 8, 10)
MIXO = (0, 2, 4, 5, 7, 9, 10)
PHRYG_DOM = (0, 1, 4, 5, 7, 8, 10)
PHRYGIAN = (0, 1, 3, 5, 7, 8, 10)
MAJ_PENTA = (0, 2, 4, 7, 9)
MIN_PENTA = (0, 3, 5, 7, 10)
HARM_MIN5 = (0, 1, 4, 5, 7, 8, 10)  # modo frigio dominante (V di minore armonica)

NOTE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "Eb": 3, "E": 4, "F": 5, "F#": 6,
        "Gb": 6, "G": 7, "Ab": 8, "A": 9, "Bb": 10, "B": 11}


@dataclass
class Chord:
    name: str
    root: int            # pitch class 0..11
    tones: tuple         # intervalli dell'accordo
    scale: tuple         # intervalli della scala per la melodia
    bars: float = 1.0    # durata in battute
    bass: int | None = None  # pitch class del basso (rivolti), default = root

    @property
    def tone_pcs(self) -> set[int]:
        return {(self.root + i) % 12 for i in self.tones}

    @property
    def scale_pcs(self) -> set[int]:
        return {(self.root + i) % 12 for i in self.scale} | self.tone_pcs

    @property
    def bass_pc(self) -> int:
        return self.root if self.bass is None else self.bass


def C(name, root, tones, scale, bars=1.0, bass=None) -> Chord:
    return Chord(name, NOTE[root], tones, scale, bars, None if bass is None else NOTE[bass])


# Evento della base: (canale, nota, velocity, durata in step da 1/16)
Ev = tuple[int, int, int, float]


@dataclass
class Style:
    key: str
    name: str
    bpm: float
    swing: float                     # 0 = dritto, 0.33 ≈ terzinato
    progression: list[Chord]
    programs: dict[int, tuple[int, int]]   # canale -> (bank, preset)
    melody_range: tuple[int, int]
    backing: Callable[["Style", int, int, Chord, Chord, random.Random], list[Ev]]
    reverb: int = 50                 # CC91 0..127
    melody_reverb: int = 60
    notes_per_beat_max: int = 4      # densità massima melodia
    strict: float = 0.2              # 0 = libero, 1 = solo note dell'accordo sui tempi forti
    extra: dict = field(default_factory=dict)

    @property
    def total_steps(self) -> int:
        return int(round(sum(c.bars for c in self.progression) * 16))

    def chord_at(self, step: int) -> tuple[Chord, int, Chord]:
        """Accordo allo step (1/16) assoluto, step dentro l'accordo, accordo successivo."""
        s = step % self.total_steps
        acc = 0
        prog = self.progression
        for i, ch in enumerate(prog):
            n = int(round(ch.bars * 16))
            if s < acc + n:
                return ch, s - acc, prog[(i + 1) % len(prog)]
            acc += n
        return prog[0], 0, prog[1 % len(prog)]


def near(pc: int, center: int) -> int:
    """Nota MIDI con pitch class pc più vicina a center."""
    base = center - ((center - pc) % 12)
    return base if center - base <= 6 else base + 12


def voicing(ch: Chord, center: int, n: int = 4, skip_root=False) -> list[int]:
    ints = list(ch.tones)
    if skip_root and len(ints) > 3:
        ints = ints[1:] + [14 if ch.tones in (MAJ7, DOM7, MIN7) else 12]
    notes = sorted(near((ch.root + i) % 12, center) for i in ints[:n])
    return notes


# ---------------------------------------------------------------- jazz
def jazz_backing(st: Style, step: int, s_in: int, ch: Chord, nxt: Chord, rng: random.Random) -> list[Ev]:
    ev: list[Ev] = []
    beat, sub = divmod(step % 16, 4)
    # walking bass in semiminime
    if sub == 0:
        if s_in == 0:
            p = near(ch.bass_pc, 40)
        elif (step % 16) == 12 or s_in + 4 >= int(ch.bars * 16):
            target = near(nxt.bass_pc, 40)
            p = target + rng.choice((-1, 1, -1, 2))  # avvicinamento cromatico
        else:
            p = near(rng.choice(sorted(ch.scale_pcs if rng.random() < .35 else ch.tone_pcs)), 41)
        ev.append((BASS, p, rng.randint(70, 88), 3.6))
    # comping: Charleston + variazioni
    hits = {0: .55, 6: .7, 10: .25, 14: .45}
    if (step % 16) in hits and rng.random() < hits[step % 16]:
        for n in voicing(ch, 60, 4, skip_root=True):
            ev.append((COMP, n, rng.randint(42, 58), rng.choice((2, 3, 5))))
    # batteria a spazzole: ride + charleston
    if sub == 0:
        ev.append((DRUMS, 51, rng.randint(48, 62), 1))
        if beat in (1, 3):
            ev.append((DRUMS, 44, 50, 1))
    elif sub == 2 and beat in (1, 3) and rng.random() < .85:
        ev.append((DRUMS, 51, rng.randint(36, 48), 1))
    if sub == 0 and beat == 0 and rng.random() < .3:
        ev.append((DRUMS, 36, 40, 1))
    return ev


# ---------------------------------------------------------------- ambient
def ambient_backing(st: Style, step: int, s_in: int, ch: Chord, nxt: Chord, rng: random.Random) -> list[Ev]:
    ev: list[Ev] = []
    n_steps = int(ch.bars * 16)
    if s_in == 0:
        for n in voicing(ch, 55, 4):
            ev.append((PAD, n, 52, n_steps - 0.5))
        ev.append((BASS, near(ch.bass_pc, 36), 55, n_steps - 0.5))
    if step % 2 == 0 and s_in > 0 and rng.random() < .22:
        pcs = sorted(ch.tone_pcs | {(ch.root + 2) % 12})
        ev.append((COMP, near(rng.choice(pcs), rng.choice((60, 67, 72))), rng.randint(30, 46), 8))
    return ev


# ---------------------------------------------------------------- classico
def classical_backing(st: Style, step: int, s_in: int, ch: Chord, nxt: Chord, rng: random.Random) -> list[Ev]:
    if step % 2:
        return []
    root = near(ch.bass_pc, 48)
    tones = sorted(near((ch.root + i) % 12, 57) for i in ch.tones[:3])
    lo, mid, hi = root, tones[1], tones[2] if tones[2] > tones[1] else tones[2] + 12
    alberti = [lo, hi, mid, hi]
    p = alberti[(step // 2) % 4]
    v = 48 if (step // 2) % 4 == 0 else 36
    ev: list[Ev] = [(COMP, p, v + rng.randint(-4, 4), 2.2)]
    if s_in == 0:
        ev.append((BASS, root - 12, 50, int(ch.bars * 16) - 1))
    return ev


# ---------------------------------------------------------------- lo-fi
def lofi_backing(st: Style, step: int, s_in: int, ch: Chord, nxt: Chord, rng: random.Random) -> list[Ev]:
    ev: list[Ev] = []
    pos = step % 16
    if s_in == 0 or (pos == 6 and rng.random() < .6):
        for n in voicing(ch, 62, 4, skip_root=rng.random() < .5):
            ev.append((COMP, n, rng.randint(44, 56), 5 if pos == 6 else 6))
    if pos in (0, 10) or (pos == 7 and rng.random() < .3):
        ev.append((BASS, near(ch.bass_pc if pos != 10 else (ch.bass_pc + 7) % 12, 40), 80, 3))
    # batteria
    if pos in (0, 7, 10) and (pos != 7 or rng.random() < .5):
        ev.append((DRUMS, 36, 72 if pos == 0 else 58, 1))
    if pos in (4, 12):
        ev.append((DRUMS, 38, 62, 1))
    if pos % 2 == 0:
        ev.append((DRUMS, 42, rng.randint(26, 44) + (10 if pos % 4 == 0 else 0), 1))
    return ev


STYLES: dict[str, Style] = {}


def _reg(s: Style):
    STYLES[s.key] = s


_reg(Style(
    key="jazz", name="Jazz notturno", bpm=104, swing=0.30,
    progression=[
        C("Fmaj7", "F", MAJ7, IONIAN), C("D7", "D", DOM7, HARM_MIN5),
        C("Gm7", "G", MIN7, DORIAN), C("C7", "C", DOM7, MIXO),
        C("Am7", "A", MIN7, AEOLIAN), C("D7", "D", DOM7, HARM_MIN5),
        C("Gm7", "G", MIN7, DORIAN, 0.5), C("C7", "C", DOM7, MIXO, 0.5), C("Fmaj7", "F", MAJ7, IONIAN),
    ],
    programs={MELODY: (0, 0), COMP: (0, 0), BASS: (0, 32), DRUMS: (128, 40)},
    melody_range=(62, 86), backing=jazz_backing, reverb=45, melody_reverb=55, strict=0.15,
))

_reg(Style(
    key="ambient", name="Ambient", bpm=68, swing=0.0,
    progression=[
        C("Cmaj9", "C", MAJ7, MAJ_PENTA, 2), C("Am9", "A", MIN7, AEOLIAN, 2),
        C("Fmaj7#11", "F", MAJ7, LYDIAN, 2), C("G7sus4", "G", SUS, MIXO, 2),
    ],
    programs={MELODY: (0, 0), COMP: (0, 0), BASS: (0, 89), PAD: (0, 89)},
    melody_range=(64, 93), backing=ambient_backing, reverb=110, melody_reverb=100,
    notes_per_beat_max=2, strict=0.5,
))

_reg(Style(
    key="classico", name="Classico", bpm=88, swing=0.0,
    progression=[
        C("C", "C", MAJ, IONIAN), C("G/B", "G", MAJ, MIXO, bass="B"),
        C("Am", "A", MIN, AEOLIAN), C("Em/G", "E", MIN, PHRYGIAN, bass="G"),
        C("F", "F", MAJ, LYDIAN), C("C/E", "C", MAJ, IONIAN, bass="E"),
        C("Dm7", "D", MIN7, DORIAN), C("G7", "G", DOM7, MIXO),
    ],
    programs={MELODY: (0, 0), COMP: (0, 0), BASS: (0, 48)},
    melody_range=(65, 91), backing=classical_backing, reverb=70, melody_reverb=70, strict=0.85,
))

_reg(Style(
    key="lofi", name="Lo-fi", bpm=78, swing=0.18,
    progression=[
        C("Fmaj7", "F", MAJ7, LYDIAN), C("E7", "E", DOM7, PHRYG_DOM),
        C("Am7", "A", MIN7, AEOLIAN), C("Gm7", "G", MIN7, DORIAN, 0.5), C("C7", "C", DOM7, MIXO, 0.5),
    ],
    programs={MELODY: (0, 0), COMP: (0, 4), BASS: (0, 33), DRUMS: (128, 0)},
    melody_range=(64, 86), backing=lofi_backing, reverb=60, melody_reverb=65, strict=0.35,
))


# Timbri per l'ensemble: "leggermente diversi", tutti a percussione/tastiera (key -> etichetta, bank, preset GM)
INSTRUMENTS: dict[str, tuple[str, int, int]] = {
    "pianoforte": ("Pianoforte", 0, 0),
    "piano_brillante": ("Pianoforte brillante", 0, 1),
    "honkytonk": ("Honky-tonk", 0, 3),
    "rhodes": ("Piano elettrico (Rhodes)", 0, 4),
    "piano_fm": ("Piano elettrico FM", 0, 5),
    "clavicembalo": ("Clavicembalo", 0, 6),
    "celesta": ("Celesta", 0, 8),
    "glockenspiel": ("Glockenspiel", 0, 9),
    "carillon": ("Carillon", 0, 10),
    "vibrafono": ("Vibrafono", 0, 11),
    "marimba": ("Marimba", 0, 12),
    "arpa": ("Arpa", 0, 46),
    "chitarra": ("Chitarra nylon", 0, 24),
    "kalimba": ("Kalimba", 0, 108),
}
# scelta automatica per i client (il pianoforte resta all'host)
AUTO_INSTRUMENTS = ["rhodes", "vibrafono", "marimba", "celesta", "arpa", "piano_fm",
                    "chitarra", "clavicembalo", "kalimba", "glockenspiel", "piano_brillante", "carillon"]
