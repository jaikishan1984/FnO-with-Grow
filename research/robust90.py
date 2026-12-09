"""Research 2026-12-09: ROBUST search. 60 days split into 3 blocks of 20 days (Sep–Oct, Oct–Nov, Nov–Dec).
A rule scores the WORST of its 3 block win rates (Wilson 90% lower bound, ≥ 8 trades per block), so it must work
in every month, not just on average. Same rule for CALL and PUT (oriented features). Desk-style sim, room ≥ 100 on.
Usage: robust90.py [target=28] [max_conds=4]"""
import math, pickle, sys
exec(open("research/search90.py").read().split("feats = [")[0].replace("NTRAIN = int(sys.argv[1]) if len(sys.argv) > 1 else 40", "NTRAIN = 40"))
TGT = sys.argv[1] if len(sys.argv) > 1 else "28"
DEPTH = int(sys.argv[2]) if len(sys.argv) > 2 else 4
blocks = [set(days[0:20]), set(days[20:40]), set(days[40:60])]
BM = [sum(1 << k for k, r in enumerate(rows) if r["day"] in b) for b in blocks]
feats = [k for k in rows[0]["f"] if k != "hm"]
atoms = []
for f in feats:
    vals = sorted(r["f"][f] for r in rows if r["f"][f] is not None)
    qs = sorted({round(vals[int(len(vals) * q / 5)], 2) for q in range(1, 5)})  # quintile cut points
    for th in qs:
        for op in (">=", "<="):
            atoms.append((f, op, th, cond_mask(f, op, th)))
for lo, hi in ((570, 660), (570, 720), (570, 840), (600, 840), (660, 900)):
    atoms.append(("hm", "in", (lo, hi), cond_mask("hm", ">=", lo) & cond_mask("hm", "<=", hi)))

def evalb(mask):
    out = []
    for bm in BM:
        w, l, o, d, p = sim(mask & bm, TGT); out.append((w, w + l + o, l))
    return out

def score(mask):
    ev = evalb(mask)
    if any(n < 8 for w, n, l in ev): return 0, ev
    return min(wilson(w, n) for w, n, l in ev), ev

beam = [((), GOLD)]; seen = {}
for depth in range(1, DEPTH + 1):
    cand = []
    for conds, m in beam:
        used = {c[0] for c in conds}
        for a in atoms:
            if a[0] in used: continue
            key = tuple(sorted(conds + ((a[0], a[1], a[2]),), key=str))
            if key in seen: continue
            nm = m & a[3]; s, ev = score(nm); seen[key] = (s, ev, nm)
            if s > 0: cand.append((s, key, nm))
    cand.sort(key=lambda x: -x[0]); beam = [(c[1], c[2]) for c in cand[:80]]
    print(f"depth {depth}: best worst-month lower bound {cand[0][0]:.2f}")
best = sorted(seen.items(), key=lambda kv: -kv[1][0])[:25]
print(f"\nTOP robust rules, target NIFTY +{TGT} before -25 (room >= 100 on). Each block = 20 days.")
for key, (s, ev, m) in best:
    w, l, o, d, p = sim(m & ALL, TGT); n = w + l + o
    blk = "  ".join(f"{w}/{nn}={100*w/nn:.0f}%" for w, nn, ll in ev)
    print(f"ALL {w}/{n} {100*w/n:.0f}% lost {l} open {o} days {d} | blocks {blk} | " + " & ".join(f"{f} {op} {th}" for f, op, th in key))
pickle.dump(best, open(f"data/research/robust90_{TGT}.pkl", "wb"))
