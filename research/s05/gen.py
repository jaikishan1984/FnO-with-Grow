"""S05 6-month study, step 1 (user, 2026-12-13): every setup hit on every closed 5-min candle, 1 Jun – 11 Dec 2026,
with the desk's own Engine and config/rules.yaml (rule set S05), plus every filter flag and each day's implied volatility.

Room ≥ 100 is taken OUT of the setups here and kept as a filter flag (RM), so combinations with and without it can be
compared. Output: data/research/s05/cands.pkl
"""
import bisect, json, math, pickle, sys, copy
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median

sys.path.insert(0, ".")
import yaml
from app import rules as R
from app.indicators import IST, ist_date
from app.groww_data import _bs

D = Path("data/research/s05")
START, END = date(2026, 6, 1), date(2026, 12, 11)
FAMILY = {"calm_pullback": "P3", "sr_bounce_ce": "SRR", "sr_reject_pe": "SRR", "sr_breakout_ce": "SRB",
          "sr_breakdown_pe": "SRB", "trend_pullback": "A", "orb_breakout": "B", "call_confluence": "SC",
          "put_confluence": "SC"}


def fam(sid: str) -> str:
    for k, v in FAMILY.items():
        if sid.startswith(k):
            return v
    raise KeyError(sid)


# ── faster Engine._index_at (bisect instead of a backwards scan) ────────────────────────────────────────────────
_T: dict = {}


def _index_at(self, candles, tf, t_end):
    ts = _T.get(id(candles))
    if ts is None:
        ts = _T[id(candles)] = [b["t"] for b in candles]
    k = bisect.bisect_right(ts, t_end - R.TFS[tf]) - 1
    return k if k >= 0 else None


R.Engine._index_at = _index_at


def black_iv(price, f, k, t, side):
    """Black-76 implied vol (no discounting) by bisection."""
    lo, hi = 0.01, 1.5
    intr = max(0.0, (f - k) if side == "CE" else (k - f))
    if price <= intr + 0.05:
        return None
    for _ in range(60):
        m = (lo + hi) / 2
        p = _bs(f, k, t, m, side)["price"]
        lo, hi = (m, hi) if p < price else (lo, m)
    return (lo + hi) / 2


def day_ivs(c5):
    """Each day's implied vol from Groww's real December-2026 monthly option prices (15-min closes): at each bar the
    three strikes nearest the parity forward (F = K + C − P), Black-76 IV of CE and PE, averaged; the day = median."""
    raw = json.load(open(D / "iv_raw.json"))
    exp = datetime(2026, 12, 29, 15, 30, tzinfo=IST).timestamp()
    by_t: dict[int, dict] = {}
    for sym, bars in raw.items():
        k, sd = int(sym[10:-2]), sym[-2:]
        for b in bars:
            by_t.setdefault(b["t"], {}).setdefault(k, {})[sd] = b["c"]
    per_day: dict = {}
    for t, ks in by_t.items():
        pairs = [(k, v["CE"], v["PE"]) for k, v in ks.items() if "CE" in v and "PE" in v]
        if not pairs:
            continue
        fwd = median(k + c - p for k, c, p in pairs)
        near = sorted(pairs, key=lambda x: abs(x[0] - fwd))[:3]
        yrs = (exp - (t + 900)) / (365 * 86400)
        vals = [v for k, c, p in near for v in (black_iv(c, fwd, k, yrs, "CE"), black_iv(p, fwd, k, yrs, "PE")) if v]
        if vals:
            per_day.setdefault(ist_date(t), []).append(median(vals))
    return {d: median(v) for d, v in per_day.items()}


def main():
    C = json.load(open(D / "candles.json"))
    c5, c15, c1 = C["5m"], C["15m"], C["1m"]
    fut = C["fut5m"]
    fut_from = fut[0]["t"] if fut else 10 ** 12
    # NIFTY futures exist in Groww only from 30 Sep: before that the futures VWAP rule uses the index's own session
    # average (volume 1 per candle); vol_ratio is optional (never blocks) in every S05 setup.
    syn = [{**b, "v": 1.0} for b in c5 if b["t"] < fut_from]
    f5 = syn + fut
    cfg = yaml.safe_load(open("config/rules.yaml"))
    room_side = {}
    for s in cfg["setups"]:
        keep = [x for x in s["all"] if x["a"] not in ("room_up", "room_down")]
        room_side[s["id"]] = len(keep) != len(s["all"])
        s["all"] = keep
    cfg["strength"]["enabled"] = False          # display only on the desk (enter_at 13); not a setup
    cfg["price_action"] = {**cfg["price_action"], "enabled": False}   # computed here (PA filter flag)
    cfg["choppy_day"] = {**cfg["choppy_day"], "enabled": False}
    cfg["day_bias"] = {**cfg["day_bias"], "enabled": True, "filter": False}
    ch_cfg = copy.deepcopy(cfg); ch_cfg["choppy_day"]["enabled"] = True
    eng, eng_ch = R.Engine(cfg), R.Engine(ch_cfg)
    S = {"5m": R.Series(c5, cfg), "15m": R.Series(c15, cfg), "fut5m": R.Series(f5, cfg)}
    room_up, room_dn = S["5m"].get("room_up"), S["5m"].get("room_down")
    m1 = {b["t"]: b for b in c1}
    order = [s["id"] for s in cfg["setups"]]
    ivs = day_ivs(c5)
    days = sorted({ist_date(b["t"]) for b in c5 if START <= ist_date(b["t"]) <= END})
    cands = []   # one row per (candle, setup) hit
    for i, b in enumerate(c5):
        d = ist_date(b["t"])
        if not (START <= d <= END):
            continue
        hits = eng.evaluate_at(S, i)
        if not hits:
            continue
        te = b["t"] + 300
        hm = datetime.fromtimestamp(te, IST).strftime("%H:%M")
        bias = eng.day_bias(S, i)
        chop = eng_ch.choppy(S, i)
        for h in hits:
            sd = h["side"]; sg = 1 if sd == "CE" else -1
            rng = b["h"] - b["l"]
            pos = ((b["c"] - b["l"]) if sg == 1 else (b["h"] - b["c"])) / rng if rng > 0 else 0.0
            mm = [m1.get(te - 60 * k) for k in (3, 2, 1)]
            net1 = sg * (mm[-1]["c"] - mm[0]["o"]) if all(mm) else None
            room = room_up[i] if sd == "CE" else room_dn[i]
            cands.append({
                "i": i, "date": d, "time": hm, "t_end": te, "setup": h["setup"], "order": order.index(h["setup"]),
                "family": fam(h["setup"]), "side": sd, "spot": b["c"],
                "RM": room is not None and room >= 100, "room": None if room is None else round(room, 1),
                "PA": pos >= 0.7 and (net1 is None or net1 >= 0), "close_pos": round(pos, 2), "net_1m": net1,
                "CH": not (chop and chop["choppy"] and hm > chop["at"]),
                "chop_eff": chop and chop["efficiency"],
                "DB": not (bias and bias["side"] and bias["side"] != sd), "bias": bias and bias["side"],
                "AM": hm <= "12:15"})
    pickle.dump({"cands": cands, "days": days, "ivs": ivs, "order": order}, open(D / "cands.pkl", "wb"))
    print(len(cands), "setup hits on", len(days), "days;", len({(c['i'], c['side']) for c in cands}), "candle/side units")
    from collections import Counter
    print(Counter(c["setup"] for c in cands))
    print("IV days", len(ivs), "min", round(min(ivs.values()), 4), "max", round(max(ivs.values()), 4),
          "missing", [str(d) for d in days if d not in ivs])


if __name__ == "__main__":
    main()
