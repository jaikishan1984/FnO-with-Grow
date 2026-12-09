"""Research 2026-12-09: the user's 5-year experience, tested on the v6 setup (P1 strong | P3, ±20 option pts):
(1) CHOPPY DAY: judge 9:15–10:30 (15 candles); if choppy, no new trades after 10:30.
(2) 15-MINUTE CONFIRMATION: the last closed 15m candle agrees with the 5m trade."""
import sys, json
sys.argv = ["x"]
exec(open("research/v6.py").read().split("\nV = {")[0])
from app.rules import Series
from app.indicators import ist_date
import yaml
cfg = yaml.safe_load(open("config/rules.yaml"))
d = json.load(open("data/research/candles_90d.json"))
c5, c15 = d["5m"], d["15m"]
S5 = Series(c5, cfg); S15 = Series(c15, cfg)
base = ((P1core & BODY(30)) | P3) & win

def report(name, m):
    a, l, o, dd, _ = sim(m, "V"); t = a + l + o
    blk = [sim(m & sum(1 << k for k, r in enumerate(rows) if r["day"] in b), "V") for b in blocks]
    print(f"{name:58s} {a}/{t} = {100*a/max(t,1):.0f}%  lost {l}  days {dd}/60 | months " +
          " / ".join(f"{100*x[0]/max(x[0]+x[1]+x[2],1):.0f}%" for x in blk))
report("v6 now (P1 strong | P3)", base)

# ---- (1) choppy day metrics on the first 15 candles (9:15–10:25 bars, known at 10:30) ----
by_day = {}
for i, b in enumerate(c5):
    by_day.setdefault(str(ist_date(b["t"])), []).append(i)
E9, E15, ADX = S5.get("ema_9"), S5.get("ema_15"), S5.get("adx")
chop = {}
for dday, idx in by_day.items():
    f = idx[:15]
    if len(f) < 15: continue
    bars = [c5[i] for i in f]
    col = [1 if b["c"] > b["o"] else -1 for b in bars]
    flips = sum(col[k] != col[k - 1] for k in range(1, 15))
    net = abs(bars[-1]["c"] - bars[0]["o"]); rng = max(b["h"] for b in bars) - min(b["l"] for b in bars)
    eff = net / rng if rng else 0
    cross = sum((E9[f[k]] - E15[f[k]]) * (E9[f[k - 1]] - E15[f[k - 1]]) < 0 for k in range(1, 15)
                if None not in (E9[f[k]], E15[f[k]], E9[f[k - 1]], E15[f[k - 1]]))
    wick = sum((b["h"] - b["l"]) - abs(b["c"] - b["o"]) for b in bars) / max(sum(b["h"] - b["l"] for b in bars), 1)
    chop[dday] = {"flips": flips, "eff": eff, "cross": cross, "adx": ADX[f[-1]] or 0, "wick": wick}

after1030 = cond_mask("hm", ">=", 635)   # entries from 10:35 (bar end) are after the 10:30 call
def skip_days(pred):
    days_ = {dd for dd, v in chop.items() if pred(v)}
    m = sum(1 << k for k, r in enumerate(rows) if r["day"] in days_)
    return m, len(days_)
print("\nCHOPPY-DAY filter: on a choppy day no new trades after 10:30 (trades before 10:30 kept)")
for name, pred in [
    ("flips ≥ 9 (colours keep alternating)", lambda v: v["flips"] >= 9),
    ("flips ≥ 8", lambda v: v["flips"] >= 8),
    ("efficiency < 0.25 (went nowhere)", lambda v: v["eff"] < 0.25),
    ("efficiency < 0.35", lambda v: v["eff"] < 0.35),
    ("EMA 9/15 crossed ≥ 2 times", lambda v: v["cross"] >= 2),
    ("EMA 9/15 crossed ≥ 3 times", lambda v: v["cross"] >= 3),
    ("ADX at 10:30 < 18", lambda v: v["adx"] < 18),
    ("ADX at 10:30 < 20", lambda v: v["adx"] < 20),
    ("wicks ≥ 55% of range (spiky)", lambda v: v["wick"] >= 0.55),
    ("flips ≥ 8 AND efficiency < 0.35", lambda v: v["flips"] >= 8 and v["eff"] < 0.35),
    ("efficiency < 0.35 AND EMA cross ≥ 2", lambda v: v["eff"] < 0.35 and v["cross"] >= 2),
    ("efficiency < 0.35 AND ADX < 20", lambda v: v["eff"] < 0.35 and v["adx"] < 20),
]:
    m, n = skip_days(pred)
    report(f"  {name} [{n} choppy days]", base & ~(m & after1030))

# ---- (2) 15-minute confirmation ----
ST15, E9_15, E21_15, RSI15 = S15.get("supertrend_dir"), S15.get("ema_9"), S15.get("ema_21"), S15.get("rsi_14")
t15 = [b["t"] for b in c15]
import bisect
def last15(t_end):
    k = bisect.bisect_right(t15, t_end - 900) - 1
    return k if k >= 0 and ist_date(c15[k]["t"]) == ist_date(t_end - 1) or k >= 0 else None
def M15(fn):
    m = 0
    for k, r in enumerate(rows):
        j = last15(r["t"] + 300)
        if j is None: continue
        sg = 1 if r["side"] == "CE" else -1
        if fn(j, sg): m |= 1 << k
    return m
print("\n15-MINUTE confirmation added to the 5m entry")
for name, fn in [
    ("15m Supertrend agrees", lambda j, sg: (ST15[j] or 0) * sg > 0),
    ("15m EMA 9 above/below EMA 21", lambda j, sg: E9_15[j] and E21_15[j] and sg * (E9_15[j] - E21_15[j]) > 0),
    ("15m close above/below EMA 9", lambda j, sg: E9_15[j] and sg * (c15[j]["c"] - E9_15[j]) > 0),
    ("15m RSI on the right side of 50", lambda j, sg: RSI15[j] and sg * (RSI15[j] - 50) > 0),
    ("15m last candle green/red with the trade", lambda j, sg: sg * (c15[j]["c"] - c15[j]["o"]) > 0),
    ("15m Supertrend AND EMA 9/21 agree", lambda j, sg: (ST15[j] or 0) * sg > 0 and E9_15[j] and E21_15[j] and sg * (E9_15[j] - E21_15[j]) > 0),
]:
    report("  " + name, base & M15(fn))
