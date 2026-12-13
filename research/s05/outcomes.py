"""S05 6-month study, step 2: for every signal candle/side, the option trade under every exit pack.

Strike: the desk's S05 pick (|delta| nearest 0.55 inside 0.35–0.70, premium ≤ ₹250), nearest weekly expiry (Tuesday),
Black-Scholes with that day's implied vol (see gen.py). Bars: option high/low/close from each 5-min NIFTY candle's
high/low/close. A candle touching both stop and target = stop. Square-off at 15:00 (close of the 14:55 candle).
Targets/stops/trailing via the desk's own app/exits.py (plan, trail_apply, trail_update, chart_levels, day_trend).

Exit packs: stop {15,20,25,30} option pts × fixed target {20,25,30,40} × target mode
  fixed  = fixed target every day
  chart  = trend day with the trade → first level on the option's own 5-min chart (≥ fixed target, ≤ +60), else fixed
  trail  = chart + trailing stop 10 pts (trend-day trades only), as in ⚙ Settings
Output: data/research/s05/outcomes.pkl
"""
import json, pickle, sys
from datetime import date, datetime, timedelta
sys.path.insert(0, ".")
from app import exits
from app.charges import breakdown
from app.groww_data import _bs
from app.indicators import IST, ist_date

D = "data/research/s05/"
LOT = 65
SLS, TGTS, MODES = (15, 20, 25, 30), (20, 25, 30, 40), ("fixed", "chart", "trail")
PACKS = [(s, t, m) for s in SLS for t in TGTS for m in MODES]
YEAR = 365 * 86400


def pack_name(p):
    s, t, m = p
    return f"SL{s} T{t} " + {"fixed": "fixed", "chart": "chart", "trail": "chart+trail10"}[m]


def main():
    P = pickle.load(open(D + "cands.pkl", "rb"))
    C = json.load(open(D + "candles.json"))
    c5 = C["5m"]
    ivs = P["ivs"]
    tdays = sorted({ist_date(b["t"]) for b in c5})
    tset = set(tdays)
    by_day: dict = {}
    for k, b in enumerate(c5):
        by_day.setdefault(ist_date(b["t"]), []).append(k)

    def expiry(d: date) -> date:
        e = d + timedelta(days=(1 - d.weekday()) % 7)        # next Tuesday (today if Tuesday)
        while e <= tdays[-1] and e not in tset and e > d:      # exchange holiday → the trading day before
            e -= timedelta(days=1)
        return e

    def px(spot, k, t, iv, sd, e_ts):
        return _bs(spot, k, max(e_ts - t, 300) / YEAR, iv, sd)

    units = sorted({(c["i"], c["side"]) for c in P["cands"]})
    out = {}
    for n, (i, sd) in enumerate(units):
        b = c5[i]
        d = ist_date(b["t"])
        iv = ivs[d]
        exd = expiry(d)
        e_ts = datetime(exd.year, exd.month, exd.day, 15, 30, tzinfo=IST).timestamp()
        te = b["t"] + 300
        spot = b["c"]
        best = None
        for k in range(int(round(spot / 50) * 50) - 700, int(round(spot / 50) * 50) + 750, 50):
            g = px(spot, k, te, iv, sd, e_ts)
            ad = abs(g["delta"])
            if g["price"] > 250 or not 0.35 <= ad <= 0.70:
                continue
            key = (abs(ad - 0.55), -ad)
            if best is None or key < best[0]:
                best = (key, k, g)
        if not best:
            out[(i, sd)] = None
            continue
        _, k, g = best
        entry = round(g["price"], 2)
        sg = 1 if sd == "CE" else -1

        def obar(j):
            x = c5[j]; t = x["t"] + 300; ivj = ivs.get(ist_date(x["t"]), iv)
            hi_ix, lo_ix = (x["h"], x["l"]) if sg == 1 else (x["l"], x["h"])
            return {"t": x["t"], "h": px(hi_ix, k, t, ivj, sd, e_ts)["price"], "l": px(lo_ix, k, t, ivj, sd, e_ts)["price"],
                    "c": px(x["c"], k, t, ivj, sd, e_ts)["price"], "ix_c": x["c"]}
        # the option's own chart before entry: previous session + today up to the signal candle
        prev = tdays[tdays.index(d) - 1]
        before = [obar(j) for j in by_day.get(prev, []) + [j for j in by_day[d] if j <= i]]
        today_ix = [c5[j] for j in by_day[d] if j <= i]
        path = []
        for j in by_day[d]:
            if j <= i:
                continue
            if datetime.fromtimestamp(c5[j]["t"] + 300, IST).strftime("%H:%M") > "15:00":
                break
            path.append((j, obar(j)))
        res = []
        for (sl, tg, mode) in PACKS:
            ex = {"sl": {"unit": "points", "value": sl},
                  "target": {"unit": "points", "normal": tg, "trend": "chart" if mode != "fixed" else "fixed-only", "trend_max": 60},
                  "trend_day": {"min_efficiency": 0.35}, "trailing": {"enabled": mode == "trail", "points": 10}}
            pl = exits.plan(entry, sd, ex, today_ix, before, te)
            pl = exits.trail_apply(pl, entry, ex)
            p = {"entry_premium": entry, "sl_premium": round(entry - pl["sl_pts"], 2), "trail": pl.get("trail")}
            if pl.get("t1_pts") is not None:
                p["t1_premium"] = entry + pl["t1_pts"]
            tgt = round(entry + pl["target_pts"], 2)
            hit = None
            trailed = False
            for j, o in path:
                if o["l"] <= p["sl_premium"]:
                    hit = (j, p["sl_premium"], "trail" if trailed else "stop", o["ix_c"])
                    break
                if o["h"] >= tgt:
                    hit = (j, tgt, "target", c5[j]["h"] if sg == 1 else c5[j]["l"])
                    break
                ns = exits.trail_update(p, o["h"])
                if ns is not None:
                    p["sl_premium"] = ns
                    trailed = True
            if not hit:
                j, o = path[-1] if path else (i, {"c": entry, "ix_c": spot})
                hit = (j, round(o["c"], 2), "15:00", o["ix_c"])
            j, xp, why, xs = hit
            pts = round(xp - entry, 2)
            chg = breakdown(entry * LOT, xp * LOT)["total"]
            res.append({"exit_i": j, "exit_time": datetime.fromtimestamp(c5[j]["t"] + 300, IST).strftime("%H:%M"),
                        "exit_prem": round(xp, 2), "result": why, "pts": pts, "exit_spot": round(xs, 2),
                        "target_pts": round(pl["target_pts"], 2), "sl_pts": pl["sl_pts"], "kind": pl["target_kind"],
                        "why": pl["target_why"], "gross": round(pts * LOT, 2), "charges": chg,
                        "net": round(pts * LOT - chg, 2)})
        out[(i, sd)] = {"strike": k, "contract": f"NIFTY {k} {sd}", "expiry": str(exd), "entry": entry,
                        "delta": round(g["delta"], 2), "iv": round(iv, 4), "packs": res}
        if n % 500 == 0:
            print(n, "/", len(units), flush=True)
    pickle.dump({"out": out, "packs": PACKS}, open(D + "outcomes.pkl", "wb"))
    ok = [v for v in out.values() if v]
    print(len(out), "units,", len(ok), "with a strike;", sum(v is None for v in out.values()), "no strike in range")


if __name__ == "__main__":
    main()
