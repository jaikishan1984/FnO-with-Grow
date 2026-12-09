"""Research 2026-12-09: compare candidate rules with the CURRENT desk rules on the same 60 Groww days, both targets."""
import pickle, sys, json, yaml
exec(open("research/search90.py").read().split("feats = [")[0])
sys.path.insert(0, "."); from datetime import datetime
from app.rules import Engine, Series
from app.indicators import IST, ist_date
blocks = [set(days[0:20]), set(days[20:40]), set(days[40:60])]
def M(*conds):
    m = GOLD
    for f, op, th in conds:
        if op == "in": m &= cond_mask(f, ">=", th[0]) & cond_mask(f, "<=", th[1])
        else: m &= cond_mask(f, op, th)
    return m
# current desk rules → mask over the same rows (engine hit on that bar & side)
cfg = yaml.safe_load(open("config/rules.yaml")); d = json.load(open("data/research/candles_90d.json"))
ser = {k: Series(v, cfg) for k, v in d.items()}; eng = Engine(cfg)
cur = 0
idx = {(r["i"], r["side"]): k for k, r in enumerate(rows)}
for i in sorted({r["i"] for r in rows}):
    for h in eng.evaluate_at(ser, i):
        if h["setup"].startswith("strength_"): continue
        k = idx.get((i, h["side"]))
        if k is not None: cur |= 1 << k
C = {
  "CURRENT desk rules (A/B/C, 9:35-12:15)": cur,
  "P1 trend dip: RSI strong but cooling, counter candle": M(("rsi", ">=", 12.98), ("rsi_slope", "<=", -1.45), ("macd", "<=", 0.21), ("run", "<=", 0)),
  "P2 morning volume push 9:30-11:00": M(("hm", "in", (570, 660)), ("volr", ">=", 1.49), ("adx_slope", ">=", -1.08), ("vwap", ">=", -2.24)),
  "P3 trend pullback, Supertrend, small candle": M(("pullback", ">=", 1), ("range", "<=", 0.79), ("st", ">=", 1), ("room", "<=", 209.6)),
  "P4 strong trend near EMA9": M(("dist20", ">=", 0.44), ("dist9", "<=", 0.75), ("e20_50", ">=", 1.5), ("volr", ">=", 0.6)),
}
C["P1 or P2 or P4"] = C["P1 trend dip: RSI strong but cooling, counter candle"] | C["P2 morning volume push 9:30-11:00"] | C["P4 strong trend near EMA9"]
for name, m in C.items():
    print(name)
    for tgt in ("28", "20"):
        w, l, o, dd, p = sim(m, tgt); n = w + l + o
        blk = []
        for b in blocks:
            bm = sum(1 << k for k, r in enumerate(rows) if r["day"] in b)
            bw, bl, bo, _, _ = sim(m & bm, tgt); blk.append(f"{100*bw/max(bw+bl+bo,1):.0f}%")
        print(f"   NIFTY +{tgt} before -25: {w}/{n} = {100*w/max(n,1):.0f}%  lost {l}  open {o}  days {dd}/60  per-month {' / '.join(blk)}  net {w*int(tgt)-l*25:+d} pts")
    # today
    mm = m; t9 = []
    while mm:
        low = mm & -mm; k = low.bit_length() - 1; mm ^= low
        if rows[k]["day"] == days[-1]: t9.append(f"{rows[k]['end']//60}:{rows[k]['end']%60:02d} {rows[k]['side']} {rows[k]['o28']}")
    print("   9 Dec bars that qualify:", ", ".join(t9[:8]) or "none")
