"""ADX variants backtest (user, 2026-12-09): does lowering / dropping the ADX rule catch more good PUT/CALL entries?
Uses the desk's own Engine on Groww's 5m/15m index + futures candles (data/research/candles_89d.json).
Score: NIFTY +28 before -25 (≈ +20 option pts on the ITM strike, the desk's premium target) and +20 before -25,
from the signal candle's close; checked on later 5m highs/lows until 15:15 (stop assumed first if both in one candle).
Desk-like: one trade at a time, entries 09:35-12:15, max 2 trades/day. Index points only; R4-R8 chain rules can't be replayed."""
import copy, json, sys
from datetime import datetime
sys.path.insert(0, ".")
import yaml
from app.rules import Engine, Series
from app.indicators import IST, ist_date

d = json.load(open("data/research/candles_89d.json"))
base = yaml.safe_load(open("config/rules.yaml"))
c5 = d["5m"]
days = sorted({ist_date(b["t"]) for b in c5})
test_days = days[1:]  # first day only warms up indicators

def hm(t): x = datetime.fromtimestamp(t, IST); return x.hour * 60 + x.minute

def outcome(i, side, tgt, sl=25):
    entry, sg, day = c5[i]["c"], (1 if side == "CE" else -1), ist_date(c5[i]["t"])
    for j in range(i + 1, len(c5)):
        x = c5[j]
        if ist_date(x["t"]) != day or hm(x["t"]) >= 15 * 60 + 15:
            return "open", j
        fav = (x["h"] - entry) if sg == 1 else (entry - x["l"])
        adv = (entry - x["l"]) if sg == 1 else (x["h"] - entry)
        if adv >= sl: return "sl", j
        if fav >= tgt: return "tgt", j
    return "open", len(c5) - 1

def variant(set_adx):
    r = copy.deepcopy(base)
    for s in r["setups"]:
        new = set_adx(s["id"])
        if new == "keep": continue
        conds = [c for c in s["all"] if c.get("a") != "adx"]
        if new is not None:
            conds.insert(1, {"tf": "5m", "op": "gte", "a": "adx", "b": new})
        s["all"] = conds
    return r

def run(name, rules, bias_gate=None):
    eng, cur = Engine(rules), Engine(base)
    ser = {tf: Series(v, rules) for tf, v in d.items()}
    trades, busy_until = [], -1
    for i, b in enumerate(c5):
        day = ist_date(b["t"])
        if day not in test_days or i <= busy_until: continue
        if sum(t["day"] == day for t in trades) >= 2: continue
        hits = eng.evaluate_at(ser, i)
        hits = [h for h in hits if not h["setup"].startswith("strength_")]
        if bias_gate:  # extra hits (beyond current rules) only when the 9:30 day bias agrees
            now = {h["side"] for h in cur.evaluate_at(ser, i) if not h["setup"].startswith("strength_")}
            bias = (eng.day_bias(ser, i) or {}).get("side")
            hits = [h for h in hits if h["side"] in now or h["side"] == bias]
        if not hits: continue
        h = hits[0]
        o28, j = outcome(i, h["side"], 28); o20, _ = outcome(i, h["side"], 20)
        trades.append({"day": day, "hm": hm(b["t"] + 300), "side": h["side"], "setup": h["setup"], "o28": o28, "o20": o20})
        busy_until = j
    n = len(trades); w28 = sum(t["o28"] == "tgt" for t in trades); l28 = sum(t["o28"] == "sl" for t in trades)
    w20 = sum(t["o20"] == "tgt" for t in trades)
    pe = [t for t in trades if t["side"] == "PE"]
    print(f"{name:38s} trades {n:3d} (PUT {len(pe):2d}) | +28 before -25: {w28:3d} won {l28:3d} lost = {100*w28/max(n,1):3.0f}% "
          f"| +20 before -25: {100*w20/max(n,1):3.0f}% | days traded {len({t['day'] for t in trades})}/{len(test_days)} "
          f"| net {28*w28-25*l28:+5d} NIFTY pts")
    return trades

print(f"{len(test_days)} days {test_days[0]} → {test_days[-1]}\n")
V = {
    "1 Current (A,B ADX≥25, C ≥30)": (variant(lambda s: "keep"), None),
    "2 A: ADX ≥ 20": (variant(lambda s: 20 if s.startswith("trend_pullback") else "keep"), None),
    "3 A: ADX ≥ 15": (variant(lambda s: 15 if s.startswith("trend_pullback") else "keep"), None),
    "4 A: no ADX": (variant(lambda s: None if s.startswith("trend_pullback") else "keep"), None),
    "5 A: no ADX only with 9:30 bias": (variant(lambda s: None if s.startswith("trend_pullback") else "keep"), True),
    "6 A,B: ADX ≥ 20": (variant(lambda s: 20 if s.startswith(("trend_pullback", "orb")) else "keep"), None),
    "7 A,B,C: no ADX": (variant(lambda s: None), None),
}
res = {k: run(k, r, g) for k, (r, g) in V.items()}
for k in ("1 Current (A,B ADX≥25, C ≥30)", "4 A: no ADX", "5 A: no ADX only with 9:30 bias"):
    print(f"\n{k}: today/yesterday")
    for t in res[k]:
        if str(t["day"]) >= "2026-12-08": print("  ", t["day"], f"{t['hm']//60}:{t['hm']%60:02d}", t["side"], t["setup"], "+28:", t["o28"], "+20:", t["o20"])
