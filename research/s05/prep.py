"""S05 6-month study, step 4: picks, shortlist, every trade of each shortlisted combination, rule impact, top results.
Plain Python types only (the workbook is written by xlsx.py). Output: data/research/s05/book.pkl
"""
import pickle, sys
from collections import defaultdict
from statistics import mean
sys.path.insert(0, ".")
from research.s05.combos import FAMS, FILTS
from research.s05.outcomes import pack_name, LOT

D = "data/research/s05/"
FAM_NAME = {"P3": "P3 calm pullback", "SRR": "Support bounce / resistance reject", "SRB": "Resistance breakout / support breakdown",
            "A": "A trend pullback", "B": "B opening-range breakout", "SC": "Sheet confluence (R1-R3)"}
FILT_NAME = {"RM": "Room >= 100", "PA": "Price-action close + last 3 one-min candles", "CH": "Choppy day: no trades after 10:30",
             "DB": "9:30 day-bias side only", "AM": "Morning only (entries until 12:15)"}
R = pickle.load(open(D + "combos.pkl", "rb"))
P = pickle.load(open(D + "cands.pkl", "rb"))
O = pickle.load(open(D + "outcomes.pkl", "rb"))
PK = O["packs"]
DAYS = P["days"]


def fams(r): return [x for k, x in enumerate(FAMS) if r[0] >> k & 1]
def filts(r): return [x for k, x in enumerate(FILTS) if r[1] >> k & 1]
def name(r): return f"{'+'.join(fams(r))} | {','.join(filts(r)) or 'none'} | {'1/day' if r[2] else 'all'} | {pack_name(PK[r[3]])}"
def nrules(r): return bin(r[0]).count("1") + bin(r[1]).count("1")
def tgp(r): return r[5] / r[4]
def mpos(r): return sum(v > 0 for v in r[12])
def steady(r): return all(v > 0 for v in r[12]) and r[13] > 0 and r[14] > 0


# ── distinct results ('Same as') ──
groups = defaultdict(list)
for r in R:
    groups[(r[4], r[5], r[6], r[7], r[8], r[9], r[11], r[12])].append(r)
rep = {}
for g in groups.values():
    best = min(g, key=lambda r: (nrules(r), r[2], r[3]))
    rep[id(best)] = len(g)
DISTINCT = [r for g in groups.values() for r in g if id(r) in rep]
same_as = {r[:4]: rep[id(r)] for r in DISTINCT}


def find(fm_list, fl_list, first, pack):
    fm = sum(1 << FAMS.index(f) for f in fm_list); fl = sum(1 << FILTS.index(f) for f in fl_list)
    return next(r for r in R if r[0] == fm and r[1] == fl and r[2] == first and PK[r[3]] == pack)


def rec_ok(r, h1=False):
    if h1:
        return r[20] >= 80 and r[21] / r[20] >= 0.65 and all(v > 0 for v in r[12][:4]) and r[13] > 0
    return r[4] >= 120 and tgp(r) >= 0.65 and steady(r)


def ret_dd(r, h1=False):
    return (r[13] / max(1000, -r[22])) if h1 else r[9] / max(1000, -r[11])


wf = max((r for r in DISTINCT if rec_ok(r, True)), key=lambda r: ret_dd(r, True))
full = max((r for r in DISTINCT if rec_ok(r)), key=ret_dd)
cur = find(FAMS, ["RM"], 0, (25, 25, "chart"))
cur_tr = find(FAMS, ["RM"], 0, (25, 25, "trail"))
cur_best = max((r for r in R if r[0] == cur[0] and r[1] == cur[1] and r[2] == 0), key=ret_dd)
PICKS = [
    ("RECOMMENDED: picked on Jun–Sep only, then held on Oct–Dec", wf,
     "rule applied to Jun–Sep ONLY (≥ 80 trades, ≥ 65% targets, every month positive, best net ÷ drawdown); Oct–Dec was never seen when it was picked"),
    ("Best net ÷ drawdown, whole period", full, "≥ 120 trades, ≥ 65% targets, profit in all 7 months and both halves; best net ÷ worst drawdown (chosen WITH Oct–Dec in view)"),
    ("Most target hits (any)", max(DISTINCT, key=lambda r: (r[5], r[9])), "the most successful trades, whatever the profit"),
    ("Most profit", max(DISTINCT, key=lambda r: r[9]), "highest net ₹ after charges"),
    ("Best target-hit % (≥ 135 trades, ~1 a day)", max((r for r in DISTINCT if r[4] >= 135), key=lambda r: (tgp(r), r[9])), "highest share of trades reaching target"),
    ("Steadiest: most profit with every month positive", max((r for r in DISTINCT if steady(r)), key=lambda r: r[9]), "profit in all 7 months and both halves"),
    ("Smallest drawdown with ≥ ₹40k net (≥ 100 trades)", max((r for r in DISTINCT if r[9] >= 40000 and r[4] >= 100), key=lambda r: (r[11], r[9])), "the shallowest losing streak among solidly profitable combinations"),
    ("Best ONE trade a day (first signal only)", max((r for r in DISTINCT if r[2] == 1 and r[4] >= 100), key=ret_dd), "only the day's first qualifying trade (≥ 100 trades); best net ÷ drawdown"),
    ("Desk today (S05 as set in rules.yaml)", cur, "all 6 setups, room ≥ 100, stop 25, target 25 / trend-day chart level up to +60, trailing off"),
    ("Desk today + trailing stop 10 (⚙ Settings)", cur_tr, "same, with the trailing-stop checkbox on (trend-day trades only)"),
    ("Desk today's setups, best exit settings", cur_best, "all 6 setups + room ≥ 100; only stop / target / mode changed (best net ÷ drawdown)"),
]

# ── shortlist ──
short, seen = [], set()
def add(r):
    if r[:4] not in seen:
        seen.add(r[:4]); short.append(r)
for _, r, _ in PICKS:
    add(r)
for key, pool, k in [(ret_dd, [r for r in DISTINCT if rec_ok(r)], 12),
                     (lambda r: r[9], [r for r in DISTINCT if steady(r)], 8),
                     (lambda r: (tgp(r), r[9]), [r for r in DISTINCT if r[4] >= 120], 8),
                     (lambda r: r[9], DISTINCT, 6),
                     (lambda r: ret_dd(r, True), [r for r in DISTINCT if rec_ok(r, True)], 8)]:
    for r in sorted(pool, key=key, reverse=True)[:k]:
        add(r)
pick_of = {}
for lbl, r, _ in PICKS:
    pick_of.setdefault(r[:4], lbl)

# ── every trade of a combination (plain replay, same rules as combos.py) ──
rows_sorted = sorted(P["cands"], key=lambda c: (c["date"], c["i"], c["order"]))


def trades_of(r):
    fs, fl, first, pk = set(fams(r)), filts(r), r[2], r[3]
    out, free, done = [], {}, set()
    for c in rows_sorted:
        d = c["date"]
        u = O["out"].get((c["i"], c["side"]))
        if c["family"] not in fs or not all(c[f] for f in fl) or not u:
            continue
        if (first and d in done) or c["i"] < free.get(d, -1):
            continue
        o = u["packs"][pk]
        free[d] = o["exit_i"]; done.add(d)
        out.append({"date": d, "entry": c["time"], "exit": o["exit_time"], "setup": c["setup"], "family": c["family"],
                    "side": c["side"], "contract": u["contract"], "expiry": u["expiry"], "spot": c["spot"],
                    "exit_spot": o["exit_spot"], "entry_prem": u["entry"], "exit_prem": o["exit_prem"], "delta": u["delta"],
                    "target_pts": o["target_pts"], "sl_pts": o["sl_pts"], "kind": o["kind"], "result": o["result"],
                    "pts": o["pts"], "charges": o["charges"], "iv": u["iv"], "why": o["why"],
                    **{f: c[f] for f in FILTS}, "room": c["room"], "bias": c["bias"] or "-",
                    "chop_eff": c["chop_eff"], "close_pos": c["close_pos"]})
    return out


SHORT = []
for k, r in enumerate(short, 1):
    tr = trades_of(r)
    net = sum(t["pts"] * LOT - t["charges"] for t in tr)
    assert len(tr) == r[4] and abs(net - r[9]) <= 2, (name(r), len(tr), r[4], net, r[9])
    SHORT.append({"id": f"S{k:02d}", "name": name(r), "fams": fams(r), "filts": filts(r), "first": r[2],
                  "pack": PK[r[3]], "pack_name": pack_name(PK[r[3]]), "same_as": same_as.get(r[:4], 1),
                  "pick": pick_of.get(r[:4], ""), "stats": r, "trades": tr})

# ── rule impact over all combinations ──
def avg(rs, f): return mean(f(r) for r in rs) if rs else 0
IMPACT = []
dims = [(f"{FAM_NAME[f]} (setup)", lambda r, k=k: r[0] >> k & 1) for k, f in enumerate(FAMS)]
dims += [(f"{FILT_NAME[f]} (filter)", lambda r, k=k: r[1] >> k & 1) for k, f in enumerate(FILTS)]
dims += [("First trade of the day only", lambda r: r[2] == 1)]
dims += [(f"Stop {s} option pts (vs other stops)", lambda r, s=s: PK[r[3]][0] == s) for s in (15, 20, 25, 30)]
dims += [(f"Fixed target {t} option pts (vs other targets)", lambda r, t=t: PK[r[3]][1] == t) for t in (20, 25, 30, 40)]
dims += [(f"Target mode: {m} (vs other modes)", lambda r, m=m: PK[r[3]][2] == m) for m in ("fixed", "chart", "trail")]
for lbl, f in dims:
    a = [r for r in R if f(r)]; b = [r for r in R if not f(r)]
    IMPACT.append([lbl, avg(a, lambda r: r[9]), avg(b, lambda r: r[9]), avg(a, lambda r: r[5]), avg(b, lambda r: r[5]),
                   avg(a, tgp), avg(b, tgp), avg(a, lambda r: r[11]), avg(b, lambda r: r[11]),
                   avg(a, lambda r: r[4]), avg(b, lambda r: r[4]), avg(a, mpos), avg(b, mpos)])

TOP = sorted(DISTINCT, key=lambda r: r[9], reverse=True)[:2000]
sid = {s["stats"][:4]: s["id"] for s in SHORT}
TOPROWS = [[k, sid.get(r[:4], ""), name(r), r[4], r[5], tgp(r), r[9], r[11], mpos(r), r[13], r[14], r[15], r[16], same_as.get(r[:4], 1)]
           for k, r in enumerate(TOP, 1)]
# walk-forward check over every Jun–Sep qualifier
wf_all = [r for r in DISTINCT if rec_ok(r, True)]
INFO = {"combos": len(R), "distinct": len(DISTINCT), "traded": sum(r[4] > 0 for r in R), "profitable": sum(r[9] > 0 for r in R),
        "steady": sum(steady(r) for r in R), "wf_n": len(wf_all), "wf_pos": sum(r[14] > 0 for r in wf_all),
        "wf_median": sorted(r[14] for r in wf_all)[len(wf_all) // 2] if wf_all else 0,
        "hits": len(P["cands"]), "units": len({(c['i'], c['side']) for c in P["cands"]}),
        "iv_min": min(P["ivs"].values()), "iv_max": max(P["ivs"].values())}
pickle.dump({"picks": [(lbl, sid[r[:4]], why) for lbl, r, why in PICKS], "short": SHORT, "impact": IMPACT, "top": TOPROWS,
             "days": DAYS, "info": INFO, "fam_name": FAM_NAME, "filt_name": FILT_NAME, "lot": LOT},
            open(D + "book.pkl", "wb"))
print(len(SHORT), "shortlisted;", INFO)
for lbl, r, _ in PICKS:
    print(f"{lbl:55s} {sid[r[:4]]} {name(r):58s} tr {r[4]} tg {r[5]} ({tgp(r):.0%}) net {r[9]:,} dd {r[11]:,} months+ {mpos(r)}/7 Jun–Sep {r[13]:,} Oct–Dec {r[14]:,}")
