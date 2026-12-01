"""Simulazione di digitazione: render offline su WAV (python -m keypiano.demo [stile] [out.wav])."""
import random
import sys
import wave

from .engine import Engine, Settings
from .keys import KeyEvent, POS

TEXT = ("Caro Marco, ti scrivo per aggiornarti sul progetto. Abbiamo finito la prima parte "
        "e domani iniziamo i test.\nFammi sapere se hai domande!\nCiao a presto")

# mappa carattere -> vk (layout US, solo per la simulazione)
_CH = dict(zip("`1234567890-=", [50, 18, 19, 20, 21, 23, 22, 26, 28, 25, 29, 27, 24]))
_CH.update(zip("qwertyuiop[]", [12, 13, 14, 15, 17, 16, 32, 34, 31, 35, 33, 30]))
_CH.update(zip("asdfghjkl;'", [0, 1, 2, 3, 5, 4, 38, 40, 37, 41, 39]))
_CH.update(zip("zxcvbnm,./", [6, 7, 8, 9, 11, 45, 46, 43, 47, 44]))
_CH["!"] = 18


def synth_events(text=TEXT, seed=1, start=0.5):
    rng = random.Random(seed)
    t = start
    evs = []
    for c in text:
        t += max(0.05, rng.gauss(0.17, 0.06))
        if c in ".,!?":
            t += 0.2
        if c == "\n":
            t += 0.9
        if rng.random() < 0.03:
            t += rng.uniform(0.8, 2.0)   # pausa per pensare
        if c == " ":
            evs.append(KeyEvent("space", .5, 4, False, t))
        elif c == "\n":
            evs.append(KeyEvent("enter", .9, 2, False, t))
        else:
            vk = _CH.get(c.lower())
            if vk is None:
                continue
            r, x = POS[vk]
            evs.append(KeyEvent("char", x, r, c.isupper(), t))
            if rng.random() < 0.02:
                t += 0.2
                evs.append(KeyEvent("backspace", .95, 0, False, t))
    return evs


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    style = args[0] if args else "jazz"
    out = args[1] if len(args) > 1 else f"/tmp/keypiano-{style}.wav"
    eng = Engine(Settings(style=style, idle_timeout=4), realtime=False)
    evs = synth_events()
    pcm = eng.render(evs[-1].t + 8, evs)
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(pcm.astype("int16").tobytes())
    import numpy as np
    print(out, f"{len(pcm)/2/44100:.1f}s", "peak", int(np.abs(pcm).max()), "events", len(evs))


if __name__ == "__main__":
    main()
