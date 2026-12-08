"""12-indicator strength meter: each indicator votes CALL, PUT or neither on a closed 5-min candle.

Index candles (5m, 15m) carry no volume on Groww, so VWAP and the volume surge use NIFTY futures 5m
candles (Groww `fetch_historical_candle_data`, "Nifty futures", segment FNO).
Settings live under `strength:` in config/rules.yaml.
"""
from __future__ import annotations

from .groww_data import TF_SECONDS

NAMES = [
    "EMA 9 vs 15 (5m)", "Close vs EMA 20 (5m)", "Supertrend 5m", "Supertrend 15m", "RSI 14 vs 50",
    "MACD histogram", "ADX trend + DI", "CPR (pivot range)", "Previous-day range break",
    "Opening candles (R3)", "VWAP (futures)", "Volume surge (futures)",
]


def _at(series, i):
    return series[i] if series is not None and 0 <= i < len(series) else None


def score(series: dict, i: int, cfg: dict) -> dict:
    """series: {'5m': Series, '15m': Series, optional 'fut5m': Series}; i = index of the closed 5m candle."""
    st = cfg.get("strength", {})
    s5 = series["5m"]
    bar = s5.c[i]
    t_end = bar["t"] + TF_SECONDS["5m"]
    g = s5.get
    items = []

    def vote(name, bull, bear, detail):
        items.append({"name": name, "vote": "CE" if bull else "PE" if bear else None, "detail": detail})

    def cmp(name, a, b, fmt="{:.0f}", label_a="", label_b=""):
        if a is None or b is None:
            return vote(name, False, False, "n/a")
        vote(name, a > b, a < b, f"{label_a}{fmt.format(a)} vs {label_b}{fmt.format(b)}")

    close = bar["c"]
    cmp(NAMES[0], _at(g("ema_9"), i), _at(g("ema_15"), i), "{:.1f}", "9: ", "15: ")
    cmp(NAMES[1], close, _at(g("ema_20"), i), "{:.1f}", "", "EMA20 ")
    d5 = _at(g("supertrend_dir"), i)
    vote(NAMES[2], d5 == 1, d5 == -1, {1: "up", -1: "down"}.get(d5, "n/a"))
    s15 = series.get("15m")
    j = None
    if s15 is not None:
        j = next((k for k in range(len(s15.c) - 1, -1, -1) if s15.c[k]["t"] + TF_SECONDS["15m"] <= t_end), None)
    d15 = _at(s15.get("supertrend_dir"), j) if j is not None else None
    vote(NAMES[3], d15 == 1, d15 == -1, {1: "up", -1: "down"}.get(d15, "n/a"))
    r = _at(g("rsi_14"), i)
    mid = st.get("rsi_mid", 50)
    vote(NAMES[4], r is not None and r > mid, r is not None and r < mid, "n/a" if r is None else f"{r:.1f}")
    m = _at(g("macd_hist"), i)
    vote(NAMES[5], m is not None and m > 0, m is not None and m < 0, "n/a" if m is None else f"{m:+.2f}")
    a, p, n = _at(g("adx"), i), _at(g("pdi"), i), _at(g("mdi"), i)
    strong = a is not None and a >= st.get("adx_min", 20)
    vote(NAMES[6], strong and p > n, strong and n > p,
         "n/a" if a is None else f"ADX {a:.0f} (+DI {p:.0f} / −DI {n:.0f})" + ("" if strong else " — weak trend"))
    tc, bc = _at(g("cpr_tc"), i), _at(g("cpr_bc"), i)
    vote(NAMES[7], tc is not None and close > tc, bc is not None and close < bc,
         "n/a" if tc is None else f"{close:.0f} vs {bc:.0f}–{tc:.0f}" + (" (inside)" if bc <= close <= tc else ""))
    ph, pl = _at(g("prev_day_high"), i), _at(g("prev_day_low"), i)
    vote(NAMES[8], ph is not None and close > ph, pl is not None and close < pl,
         "n/a" if ph is None else f"{close:.0f} vs {pl:.0f}–{ph:.0f}" + (" (inside)" if pl <= close <= ph else ""))
    o = _at(g("opening_signal"), i)
    vote(NAMES[9], o == 1, o == -1, {1: "CALL side", -1: "PUT side", 0: "no bias yet"}.get(o, "n/a"))
    fut = series.get("fut5m")
    k = None
    if fut is not None and fut.c:
        k = next((x for x in range(len(fut.c) - 1, -1, -1) if fut.c[x]["t"] == bar["t"]), None)
    if k is None:
        vote(NAMES[10], False, False, "no futures data")
        vote(NAMES[11], False, False, "no futures data")
    else:
        fc, vw, vr = fut.c[k]["c"], _at(fut.get("vwap"), k), _at(fut.get("vol_ratio"), k)
        vote(NAMES[10], vw is not None and fc > vw, vw is not None and fc < vw,
             "n/a" if vw is None else f"fut {fc:.0f} vs VWAP {vw:.0f}")
        surge = vr is not None and vr >= st.get("volume_surge", 1.5)
        green, red = fut.c[k]["c"] > fut.c[k]["o"], fut.c[k]["c"] < fut.c[k]["o"]
        vote(NAMES[11], surge and green, surge and red,
             "n/a" if vr is None else f"{vr:.1f}× avg" + (" green" if green else " red" if red else "") + ("" if surge else " (no surge)"))
    optional = set(st.get("optional", ["MACD histogram", "Volume surge (futures)"]))  # user: MACD & volume never decide
    for x in items:
        x["optional"] = x["name"] in optional
    core = [x for x in items if not x["optional"]]
    ce = sum(x["vote"] == "CE" for x in items)
    pe = sum(x["vote"] == "PE" for x in items)
    return {"CE": ce, "PE": pe, "total": len(items), "items": items,
            "core_CE": sum(x["vote"] == "CE" for x in core), "core_PE": sum(x["vote"] == "PE" for x in core), "core_total": len(core)}


def entry_side(sc: dict, cfg: dict) -> str | None:
    """Strength setup: enough indicators agree for one side and few for the other."""
    st = cfg.get("strength", {})
    if not st.get("enabled", True):
        return None
    need, opp = st.get("enter_at", 9), st.get("max_opposite", 3)
    for side, other in (("CE", "PE"), ("PE", "CE")):
        if sc[side] >= need and sc[other] <= opp:
            return side
    return None
