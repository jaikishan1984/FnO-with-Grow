"""Check combos.py's fast bitmask replay against a plain step-by-step replay on random combinations."""
import pickle, random, sys
sys.path.insert(0, ".")
from research.s05.combos import FAMS, FILTS
D = "data/research/s05/"
P = pickle.load(open(D + "cands.pkl", "rb")); O = pickle.load(open(D + "outcomes.pkl", "rb"))
R = {(r[0], r[1], r[2], r[3]): r for r in pickle.load(open(D + "combos.pkl", "rb"))}
rows = sorted(P["cands"], key=lambda c: (c["date"], c["i"], c["order"]))
random.seed(7)
keys = random.sample(list(R), 25) + [(sum(1 << k for k in range(6)), 1, 0, O["packs"].index((25, 25, "chart")))]
bad = 0
for fm, flt, first, pk in keys:
    fams = {f for k, f in enumerate(FAMS) if fm >> k & 1}
    fl = [f for k, f in enumerate(FILTS) if flt >> k & 1]
    n = tg = 0; net = 0.0; free = {}; done = set()
    for c in rows:
        d = c["date"]
        if c["family"] not in fams or not all(c[f] for f in fl) or not O["out"].get((c["i"], c["side"])):
            continue
        if first and d in done:
            continue
        if c["i"] < free.get(d, -1):
            continue
        o = O["out"][(c["i"], c["side"])]["packs"][pk]
        free[d] = o["exit_i"]; done.add(d)
        n += 1; tg += o["result"] == "target"; net += o["net"]
    r = R.get((fm, flt, first, pk))
    same = r and r[4] == n and r[5] == tg and abs(r[9] - net) <= 1
    bad += not same
    print("OK " if same else "BAD", sorted(fams), fl, "first" if first else "all", O["packs"][pk], n, tg, round(net), "|", r and (r[4], r[5], r[9]))
print("mismatches:", bad, "of", len(keys))
