"""Impronta del rendering in modalità singola: deve restare identica dopo ogni refactor."""

import hashlib
import json
import sys

from keypiano.demo import synth_events
from keypiano.engine import Engine, Settings

CASES = [
    dict(style="jazz"),
    dict(style="ambient"),
    dict(style="classico"),
    dict(style="lofi"),
    dict(style="jazz", quantize=True, chord_window=0.045),
    dict(style="classico", modulation=8.0, octaves=5.0),
    dict(style="lofi", auto_base=False, tempo_scale=1.15, improv=1.0),
]


def fingerprint(case: dict, seed: int, events=False) -> str:
    base = dict(
        idle_timeout=4,
        octaves=3.0,
        chord_window=0.0,
        modulation=0.0,
        key_pull=0.0,
        ritardando=False,
        enter_wrap=False,
    )  # valori dell'impronta originale
    eng = Engine(Settings(**{**base, **case}), realtime=False)
    notes = []
    try:
        eng.rng.seed(seed)
        eng.generator.rng.seed(seed)
        if case.get("modulation"):
            eng._mod_due = eng._next_mod_time(eng.now())
        if events:

            def note(ch, pitch, vel, dur, t=None):
                notes.append(
                    [
                        ch,
                        pitch,
                        round(float(vel), 6),
                        round(dur, 6),
                        round(eng.now() if t is None else t, 6),
                    ]
                )

            eng._note = note
        evs = synth_events(seed=seed)
        pcm = eng.render(evs[-1].t + 6, evs)
        data = json.dumps(notes).encode() if events else pcm.tobytes()
        return hashlib.sha1(data).hexdigest()[:16]
    finally:
        eng.stop()


if __name__ == "__main__":
    events = "--events" in sys.argv
    reference = "tests/solo_events.txt" if events else "tests/solo_fingerprint.txt"
    lines = [
        f"{i} {c} {fingerprint(c, s, events)}"
        for i, c in enumerate(CASES)
        for s in (1, 2)
    ]
    out = "\n".join(lines)
    if "save" in sys.argv:
        open(reference, "w").write(out + "\n")
        print(out)
    else:
        ref = open(reference).read().strip()
        ok = ref == out
        if not ok:
            for a, b in zip(ref.splitlines(), out.splitlines()):
                print(("OK   " if a == b else "DIFF ") + b)
        print("IDENTICO" if ok else "DIVERSO")
        sys.exit(0 if ok else 1)
