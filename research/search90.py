"""Research 2026-12-09: search indicator-range rules (same rule for CALL and PUT, features oriented by side) on the
first 40 days, desk-style simulation (one trade at a time, max 3/day, entry at the 5m close), goal NIFTY +28 before −25.
Ranks by the 90% Wilson lower bound of the win rate (punishes rules with few trades), then checks the last 20 unseen days.
Golden rule always on: room ≥ 100."""
import math, pickle, sys
rows = pickle.load(open("data/research/rows90.pkl", "rb"))
days = sorted({r["day"] for r in rows})
NTRAIN = int(sys.argv[1]) if len(sys.argv) > 1 else 40
train, test = set(days[:NTRAIN]), set(days[NTRAIN:])
N = len(rows)
TRAIN = sum(1 << k for k, r in enumerate(rows) if r["day"] in train)
TEST = sum(1 << k for k, r in enumerate(rows) if r["day"] in test)
ALL = TRAIN | TEST


def cond_mask(feat, op, th):
    m = 0
    for k, r in enumerate(rows):
        v = r["f"][feat]
        if v is not None and (v >= th if op == ">=" else v <= th):
            m |= 1 << k
    return m


GOLD = cond_mask("room", ">=", 100)


def sim(mask, key="28", max_day=3):
    w = l = o = 0; busy = -1; per = {}; pts = 0
    m = mask
    while m:
        low = m & -m; k = low.bit_length() - 1; m ^= low
        r = rows[k]
        if r["i"] <= busy or per.get(r["day"], 0) >= max_day:
            continue
        per[r["day"]] = per.get(r["day"], 0) + 1
        res = r["o" + key]; busy = r["x" + key]
        w += res == "tgt"; l += res == "sl"; o += res == "open"
        pts += r["p28"] if key == "28" else 0
    return w, l, o, len(per), pts


def wilson(w, n, z=1.2816):
    if n == 0: return 0
    p = w / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


feats = [k for k in rows[0]["f"] if k not in ("hm",)]
atoms = []
trows = [r for r in rows if r["day"] in train]
for f in feats:
    vals = sorted(r["f"][f] for r in trows if r["f"][f] is not None)
    qs = sorted({round(vals[int(len(vals) * q / 10)], 2) for q in range(1, 10)})
    for th in qs:
        for op in (">=", "<="):
            atoms.append((f, op, th, cond_mask(f, op, th)))
for lo, hi in ((570, 660), (570, 720), (600, 780), (660, 900), (570, 840), (720, 900)):
    m = cond_mask("hm", ">=", lo) & cond_mask("hm", "<=", hi)
    atoms.append(("hm", "in", (lo, hi), m))
print(len(atoms), "atomic conditions,", len(train), "train days,", len(test), "test days")

MIN_TRADES = int(len(train) * 0.6)


def score(mask):
    w, l, o, d, pts = sim(mask & TRAIN)
    n = w + l + o
    return (wilson(w, n) if n >= MIN_TRADES else 0), w, n


beam = [((), GOLD)]
seen = {}
for depth in range(1, 6):
    cand = []
    for conds, m in beam:
        used = {c[0] for c in conds}
        for a in atoms:
            if a[0] in used: continue
            nm = m & a[3]
            key = tuple(sorted(conds + ((a[0], a[1], a[2]),), key=str))
            if key in seen: continue
            s, w, n = score(nm)
            seen[key] = (s, w, n, nm)
            if s > 0: cand.append((s, key, nm))
    cand.sort(key=lambda x: -x[0])
    beam = [(c[1], c[2]) for c in cand[:60]]
    print(f"depth {depth}: best train lower-bound {cand[0][0]:.2f}" if cand else f"depth {depth}: none")

best = sorted(seen.items(), key=lambda kv: -kv[1][0])[:40]
print("\nTOP rules by TRAIN score → then the unseen TEST days (room ≥ 100 always on)")
for key, (s, w, n, m) in best:
    tw, tl, to, td, tp = sim(m & TEST)
    tn = tw + tl + to
    aw, al, ao, ad, ap = sim(m & ALL)
    an = aw + al + ao
    txt = " & ".join(f"{f} {op} {th}" for f, op, th in key)
    print(f"train {w}/{n} {100*w/n:.0f}% | TEST {tw}/{tn} {100*tw/max(tn,1):.0f}% (lost {tl}) | ALL {aw}/{an} {100*aw/max(an,1):.0f}% "
          f"{ad}d {ap:+.0f}pts | {txt}")
pickle.dump(best, open("data/research/search90_best.pkl", "wb"))
