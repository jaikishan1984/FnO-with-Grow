"""How well does Black-Scholes with the day's December-monthly IV price REAL weekly contracts? (2-11 Dec, expiry 15 Dec)
Read-only Groww data calls. Prints bias and average error, overall and by moneyness."""
import asyncio, json, pickle, sys
from datetime import date, datetime
from statistics import mean, median
sys.path.insert(0, ".")
from app.groww_data import parse_candles, _bs
from app.indicators import IST, ist_date
D = "data/research/s05/"
async def main():
    import app.main as m
    P = pickle.load(open(D + "cands.pkl", "rb")); ivs = P["ivs"]
    c5 = {b["t"]: b for b in json.load(open(D + "candles.json"))["5m"]}
    exp = datetime(2026, 12, 15, 15, 30, tzinfo=IST).timestamp()
    rows = []
    for k in range(25500, 26400, 100):
        for sd in ("CE", "PE"):
            sym = f"NIFTY26D15{k}{sd}"
            raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": sym, "segment": "FNO",
                                        "interval_in_minutes": 5, "start_date": "2026-12-02", "end_date": "2026-12-11"})
            for b in parse_candles(raw):
                ix = c5.get(b["t"]); d = ist_date(b["t"])
                if not ix or d not in ivs or b["c"] < 20:
                    continue
                yrs = (exp - (b["t"] + 300)) / (365 * 86400)
                est = _bs(ix["c"], k, yrs, ivs[d], sd)
                if not 0.3 <= abs(est["delta"]) <= 0.8:
                    continue
                rows.append((d, sd, k, abs(est["delta"]), b["c"], est["price"]))
    err = [(e - r) / r for *_, r, e in rows]
    print(len(rows), "real 5-min closes (|delta| 0.3-0.8) · bias", f"{mean(err):+.1%}", "· avg abs error", f"{mean(abs(x) for x in err):.1%}",
          "· median abs", f"{median(abs(x) for x in err):.1%}")
    for d in sorted({r[0] for r in rows}):
        e = [(x[5] - x[4]) / x[4] for x in rows if x[0] == d]
        print(" ", d, len(e), f"bias {mean(e):+.1%}", f"abs {mean(abs(v) for v in e):.1%}")
    # points error matters more for ±25-pt exits: average move error of a 25-pt real move
    print("avg abs error in premium points:", round(mean(abs(x[5] - x[4]) for x in rows), 1))
# asyncio.run(main())

async def moves():
    """Premium CHANGE over the next 30 / 60 min: estimate vs real (what ±25-pt exits depend on)."""
    import app.main as m
    P = pickle.load(open(D + "cands.pkl", "rb")); ivs = P["ivs"]
    c5 = {b["t"]: b for b in json.load(open(D + "candles.json"))["5m"]}
    exp = datetime(2026, 12, 15, 15, 30, tzinfo=IST).timestamp()
    out = {6: [], 12: []}
    for k in range(25500, 26400, 100):
        for sd in ("CE", "PE"):
            raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": f"NIFTY26D15{k}{sd}", "segment": "FNO",
                                        "interval_in_minutes": 5, "start_date": "2026-12-02", "end_date": "2026-12-11"})
            bars = sorted(parse_candles(raw), key=lambda b: b["t"])
            byt = {b["t"]: b for b in bars}
            def est(t):
                ix = c5.get(t)
                return ix and _bs(ix["c"], k, (exp - (t + 300)) / (365 * 86400), ivs[ist_date(t)], sd)
            for b in bars:
                e0 = est(b["t"])
                if not e0 or not 0.35 <= abs(e0["delta"]) <= 0.75:
                    continue
                for n in out:
                    t2 = b["t"] + 300 * n
                    b2 = byt.get(t2); e2 = est(t2) if b2 else None
                    if b2 and e2 and ist_date(t2) == ist_date(b["t"]):
                        out[n].append((b2["c"] - b["c"], e2["price"] - e0["price"]))
    for n, v in out.items():
        big = [x for x in v if abs(x[0]) >= 15]
        same = sum((r > 0) == (e > 0) for r, e in big) / len(big)
        ratio = median(e / r for r, e in big)
        print(f"{n*5} min: {len(v)} pairs · avg |real move| {mean(abs(r) for r, e in v):.1f} · avg |est - real| {mean(abs(e - r) for r, e in v):.1f} pts"
              f" · moves ≥15 pts: same direction {same:.0%}, est/real median {ratio:.2f}")
asyncio.run(moves())
