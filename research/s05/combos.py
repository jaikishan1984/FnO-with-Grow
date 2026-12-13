"""S05 6-month study, step 3: every combination, one trade at a time, on 135 Groww days (1 Jun – 11 Dec 2026).

Setup families (on/off): P3 calm pullback · SRR support bounce / resistance reject · SRB breakout / breakdown ·
A trend pullback · B opening-range breakout · SC sheet confluence  → 63 mixes
Filters (on/off): RM room ≥ 100 · PA price-action close (+ last 3 one-min candles) · CH choppy day after 10:30 ·
DB 9:30 day-bias side only · AM entries until 12:15  → 32 mixes
Trades a day: all / first only → 2.  Exit packs (outcomes.py) → 48.  Total 193,536.

The desk takes the first passing setup on a candle (rules.yaml order), one trade at a time; a new trade can start on
the candle in which the previous one closed. Output: data/research/s05/combos.pkl
"""
import pickle, sys, time
from itertools import combinations
from multiprocessing import get_context
sys.path.insert(0, ".")

D = "data/research/s05/"
FAMS = ["P3", "SRR", "SRB", "A", "B", "SC"]
FILTS = ["RM", "PA", "CH", "DB", "AM"]
G = {}


def load():
    P = pickle.load(open(D + "cands.pkl", "rb"))
    O = pickle.load(open(D + "outcomes.pkl", "rb"))
    days = P["days"]
    rows = sorted(P["cands"], key=lambda c: (c["date"], c["i"], c["order"]))
    per = {d: [] for d in days}
    for c in rows:
        per[c["date"]].append(c)
    DAYS = []
    for d in days:
        cs = per[d]
        base = 0
        fam = {f: 0 for f in FAMS}
        fail = {f: 0 for f in FILTS}
        for b, c in enumerate(cs):
            if O["out"].get((c["i"], c["side"])):
                base |= 1 << b
            fam[c["family"]] |= 1 << b
            for f in FILTS:
                if not c[f]:
                    fail[f] |= 1 << b
        famOR = [0] * 64
        for m in range(64):
            for k, f in enumerate(FAMS):
                if m >> k & 1:
                    famOR[m] |= fam[f]
        failOR = [0] * 32
        for m in range(32):
            for k, f in enumerate(FILTS):
                if m >> k & 1:
                    failOR[m] |= fail[f]
        DAYS.append({"date": d, "cands": [(c["i"], c["side"]) for c in cs], "base": base, "famOR": famOR, "failOR": failOR})
    return DAYS, O["out"], O["packs"]


def day_sim(day, mask, pk, first):
    key = (mask, pk, first)
    memo = day.setdefault("memo", {})
    r = memo.get(key)
    if r is not None:
        return r
    out = G["out"]
    free = -1
    tr = []
    n = tg = st = trl = sq = 0
    net = chg = 0.0
    run = mx = 0.0
    mn = 0.0
    idd = 0.0
    k = 0
    m = mask
    cands = day["cands"]
    while m:
        if m & 1:
            i, sd = cands[k]
            if i >= free:
                o = out[(i, sd)]["packs"][pk]
                free = o["exit_i"]
                tr.append(k)
                n += 1
                res = o["result"]
                if res == "target": tg += 1
                elif res == "stop": st += 1
                elif res == "trail": trl += 1
                else: sq += 1
                net += o["net"]; chg += o["charges"]
                run += o["net"]
                if run > mx: mx = run
                if run < mn: mn = run
                if run - mx < idd: idd = run - mx
                if first:
                    break
        m >>= 1
        k += 1
    r = (n, tg, st, trl, sq, net, chg, mn, mx, idd, tuple(tr))
    memo[key] = r
    return r


def init():
    G["days"], G["out"], G["packs"] = load()
    ds = [d["date"] for d in G["days"]]
    G["month"] = [d.month for d in ds]
    G["half2"] = [d.month >= 10 for d in ds]
    G["last30"] = [k >= len(ds) - 30 for k in range(len(ds))]


def run_fam(fm):
    days = G["days"]
    res = []
    for flt in range(32):
        for first in (0, 1):
            for pk in range(len(G["packs"])):
                n = tg = st = trl = sq = 0
                net = chg = 0.0
                S = P = 0.0
                dd = 0.0
                months = [0.0] * 13
                h1 = h2 = l30 = 0.0
                dtg = dprof = 0
                besthits, bestday = 0, -1
                hn = htg = 0
                hS = hP = hdd = 0.0
                for k, day in enumerate(days):
                    mask = day["famOR"][fm] & ~day["failOR"][flt] & day["base"]
                    if not mask:
                        continue
                    r = day_sim(day, mask, pk, first)
                    if not r[0]:
                        continue
                    n += r[0]; tg += r[1]; st += r[2]; trl += r[3]; sq += r[4]; net += r[5]; chg += r[6]
                    dd = min(dd, S + r[7] - P, r[9])
                    P = max(P, S + r[8])
                    S += r[5]
                    months[G["month"][k]] += r[5]
                    if G["half2"][k]: h2 += r[5]
                    else:
                        h1 += r[5]; hn += r[0]; htg += r[1]
                        hdd = min(hdd, hS + r[7] - hP, r[9]); hP = max(hP, hS + r[8]); hS += r[5]
                    if G["last30"][k]: l30 += r[5]
                    if r[1] or r[3]: dtg += 1
                    if r[5] > 0: dprof += 1
                    if r[1] > besthits: besthits, bestday = r[1], k
                if n:
                    res.append((fm, flt, first, pk, n, tg, st, trl, sq, round(net), round(chg), round(dd),
                                tuple(round(months[mo]) for mo in range(6, 13)), round(h1), round(h2), round(l30),
                                dtg, dprof, besthits, bestday, hn, htg, round(hdd)))
    return res


def main():
    t0 = time.time()
    ctx = get_context("fork")
    with ctx.Pool(8, initializer=init) as pool:
        allr = []
        for k, r in enumerate(pool.imap_unordered(run_fam, range(1, 64))):
            allr.extend(r)
            print(f"{k + 1}/63 family mixes done, {len(allr)} combos, {time.time() - t0:.0f}s", flush=True)
    pickle.dump(allr, open(D + "combos.pkl", "wb"))
    print("saved", len(allr))


if __name__ == "__main__":
    main()
