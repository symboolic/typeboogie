"""Nodo ensemble senza interfaccia, per test: python tests/ensemble_node.py ROLE NAME OUT.json DURATA [inizio-fine,...]"""
import json
import random
import sys
import threading
import time

from keypiano.demo import synth_events
from keypiano.engine import Engine, Settings

role, name, out, dur = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
windows = [tuple(map(float, w.split("-"))) for w in sys.argv[5].split(",")] if len(sys.argv) > 5 and sys.argv[5] else []
audio = "--audio" in sys.argv

eng = Engine(Settings(style="jazz", turn_bars=2, idle_timeout=30, modulation=float(sys.argv[6]) if len(sys.argv) > 6 and sys.argv[6] != "--audio" else 0.0),
             audio=audio)
if role != "solo":
    ens = eng.start_ensemble(role, name)
t0 = time.perf_counter()
log = {"name": name, "role": role, "samples": [], "notes": [], "roles": []}
orig_on_local = ens.on_local_notes


def on_local(notes, when):
    log["notes"].append([time.perf_counter(), [n.pitch for n in notes]])
    log["roles"].append([time.perf_counter(), ens.my_role()])
    return orig_on_local(notes, when)


ens.on_local_notes = on_local


def typist():
    rng = random.Random(hash(name) & 0xffff)
    for a, b in windows:
        while time.perf_counter() - t0 < a:
            time.sleep(0.01)
        evs = synth_events(seed=rng.randint(0, 999))
        base = time.perf_counter()
        e0 = evs[0].t
        for ev in evs:
            target = base + ev.t - e0
            if target - t0 > b:
                break
            time.sleep(max(0, target - time.perf_counter()))
            ev.t = time.perf_counter()
            eng.on_key(ev)


threading.Thread(target=typist, daemon=True).start()
while time.perf_counter() - t0 < dur:
    now = time.perf_counter()
    with eng._lock:
        step = int(ens.clock.step_at(now))
        ch, s_in, _ = eng.chord_at(step)
        log["samples"].append([now, f"{ch.name}/{ch.root}", eng.transpose, ens.baton and ens.name_of(ens.baton),
                               eng.ens.clock.bpm])
    time.sleep(0.05)
log["stats"] = ens.stats
log["peers"] = [p.name for p in ens.net.alive()]
json.dump(log, open(out, "w"))
eng.stop()
