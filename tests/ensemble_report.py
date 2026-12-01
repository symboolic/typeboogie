import bisect, json
L = {n: json.load(open(f"/tmp/kp_{n}.json")) for n in ("stage", "anna", "bruno")}
st = L["stage"]; t0 = st["samples"][0][0]
print("stage stats:", st["stats"], "| peers:", st["peers"])
print("bpm stage/anna:", st["samples"][-1][4], L["anna"]["samples"][-1][4])
# accordo uguale negli stessi istanti?
for n in ("anna", "bruno"):
    pl = L[n]["samples"]; ts = [s[0] for s in pl]
    tot = agree = 0; mism = []
    for s in st["samples"]:
        if s[0] - t0 < 4: continue
        i = bisect.bisect_left(ts, s[0])
        if i >= len(pl) or abs(pl[i][0] - s[0]) > 0.03: continue
        tot += 1
        if pl[i][1] == s[1] and pl[i][2] == s[2]: agree += 1
        else: mism.append(round(s[0] - t0, 2))
    print(f"{n}: accordo identico al palco {agree}/{tot} campioni; diversi a t={mism[:12]}")
# transposizioni viste
print("tonalità sul palco nel tempo:", sorted({(s[2]) for s in st["samples"]}))
seq = []
for s in st["samples"]:
    if not seq or seq[-1][1] != s[3]: seq.append((round(s[0] - t0, 1), s[3]))
print("testimone (palco):", seq)
for n in ("anna", "bruno"):
    seq = []
    for t, r in L[n]["roles"]:
        if not seq or seq[-1][1] != r: seq.append((round(t - t0, 1), r))
    print(f"ruolo di {n}:", seq)
