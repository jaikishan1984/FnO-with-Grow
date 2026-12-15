"""Stop, target and lot size for a new trade (user, 2026-12-13, rule set S05). Settings: `exits:` and `sizing:` in
config/rules.yaml.

Stop: `exits.sl` = {unit: pct | points, value}: pct = % of the entry premium (25 → a ₹200 option stops at ₹150).
Target, decided when the trade is opened:
  * TREND DAY WITH THE TRADE (`exits.trend_day`): NIFTY's net move from 9:15 to the signal candle is at least
    `min_efficiency` of the day's high–low range so far, in the trade's direction (CALL up, PUT down).
    Then the target is the FIRST resistance on the option's own 5-min chart (CE or PE premium): a swing high, today's
    high or the previous session's high, at least `trend_min` and at most `trend_max` above the entry.
    No level in that band → `trend_no_level`.
  * Any other day (choppy, sideways or trending against the trade) → `normal`.
Lots: `sizing.mode` fixed → `sizing.lots`; capital → whole lots that today's capital (Groww balance, else guardrails
capital_inr) buys at the entry premium (₹15,000 and ₹100 × 65 = ₹6,500 a lot → 2.3 → 2 lots), never more than guardrails
max_lots_per_trade; below one lot → no trade.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


def points(entry: float, spec: dict | float | None, default: float) -> float:
    """{unit: pct, value: 25} → 25 % of the entry premium in option points; {unit: points, value: 25} → 25."""
    if spec is None:
        return float(default)
    if not isinstance(spec, dict):
        spec = {"unit": "pct", "value": spec}
    v = float(spec.get("value", default))
    return round(entry * v / 100, 2) if spec.get("unit", "pct") == "pct" else v


def _amount(entry: float, unit: str, v) -> float:
    return points(entry, {"unit": unit, "value": v}, 0)


def day_trend(bars_5m: list[dict], side: str, cfg: dict) -> dict:
    """Today's 5-min index candles up to the signal candle → is it a trend day in the trade's direction?"""
    eff_min = float(cfg.get("min_efficiency", 0.35))
    if not bars_5m:
        return {"trend": False, "why": "no candles"}
    from .indicators import ist_date
    day = ist_date(bars_5m[-1]["t"])
    today = [b for b in bars_5m if ist_date(b["t"]) == day]
    hi, lo = max(b["h"] for b in today), min(b["l"] for b in today)
    net = today[-1]["c"] - today[0]["o"]
    eff = abs(net) / (hi - lo) if hi > lo else 0.0
    up = net > 0
    with_trade = (side == "CE" and up) or (side == "PE" and not up)
    trend = eff >= eff_min and with_trade
    word = "up" if up else "down"
    why = (f"9:15→now NIFTY {net:+.0f} of a {hi - lo:.0f}-pt range ({eff:.0%}): "
           + (f"trend day {word}, with the trade" if trend else
              f"trend day {word}, against the trade" if eff >= eff_min else f"not trending (< {eff_min:.0%})"))
    return {"trend": trend, "eff": round(eff, 3), "net": round(net, 1), "range": round(hi - lo, 1), "why": why}


def chart_levels(option_bars: list[dict], before_t: int) -> list[dict]:
    """Resistance levels on the option's own 5-min chart, from candles that closed before the entry:
    swing highs (higher than the 2 candles on each side), today's high and the previous session's high."""
    from .indicators import ist_date
    bars = sorted((b for b in option_bars if b["t"] + 300 <= before_t), key=lambda b: b["t"])
    if not bars:
        return []
    out = []
    for k in range(2, len(bars) - 2):
        h = bars[k]["h"]
        if all(h > bars[k + d]["h"] for d in (-2, -1, 1, 2)):
            out.append({"price": h, "what": f"swing high {_hm(bars[k]['t'])}"})
    days = sorted({ist_date(b["t"]) for b in bars})
    today = [b for b in bars if ist_date(b["t"]) == days[-1]]
    if today:
        out.append({"price": max(b["h"] for b in today), "what": "today's high"})
    if len(days) > 1:
        prev = [b for b in bars if ist_date(b["t"]) == days[-2]]
        out.append({"price": max(b["h"] for b in prev), "what": "previous session high"})
    return out


def _hm(t: int) -> str:
    from datetime import datetime
    from .indicators import IST
    return datetime.fromtimestamp(t, IST).strftime("%H:%M")


def plan(entry: float, side: str, ex: dict, bars_5m: list[dict], option_bars: list[dict] | None, entry_t: int) -> dict:
    """Stop and target (option points) for a trade bought at `entry`."""
    tc = ex.get("target") or {}
    unit = tc.get("unit", "pct")
    sl = points(entry, ex.get("sl"), ex.get("premium_sl_points", 20))
    normal = _amount(entry, unit, tc.get("normal", 25))
    tr = day_trend(bars_5m, side, ex.get("trend_day") or {})
    out = {"sl_pts": sl, "target_pts": normal, "trend": tr, "target_kind": "normal",
           "target_why": f"{tc.get('normal', 25)}{'%' if unit == 'pct' else ' pts'} (not a trend day for this trade: {tr['why']})"}
    if not tr["trend"] or tc.get("trend", "chart") != "chart":
        if tr["trend"] and isinstance(tc.get("trend"), (int, float)):
            out.update(target_pts=_amount(entry, unit, tc["trend"]), target_kind="trend",
                       target_why=f"trend day: fixed {tc['trend']}{'%' if unit == 'pct' else ' pts'} ({tr['why']})")
        elif tc.get("trend") == "fixed":  # always the fixed target (opening scalp, user 2026-12-15)
            out["target_why"] = f"{tc.get('normal', 25)}{'%' if unit == 'pct' else ' pts'} fixed (scalp: same target every day)"
        return out
    lo = entry + _amount(entry, unit, tc.get("trend_min", tc.get("normal", 25)))
    hi = entry + _amount(entry, unit, tc.get("trend_max", 60))
    lv = sorted((x for x in chart_levels(option_bars or [], entry_t) if lo <= x["price"] <= hi), key=lambda x: x["price"])
    if lv:
        first = lv[0]
        out.update(target_pts=round(first["price"] - entry, 2), target_kind="chart", chart_level=first,
                   target_why=f"trend day: first level on the {side} chart, {first['what']} ₹{first['price']:.2f} ({tr['why']})")
    else:
        v = tc.get("trend_no_level", tc.get("normal", 25))
        out.update(target_pts=_amount(entry, unit, v), target_kind="trend",
                   target_why=f"trend day, but no {side} chart level between "
                              f"+{tc.get('trend_min', tc.get('normal', 25))} and +{tc.get('trend_max', 60)}"
                              f"{'%' if unit == 'pct' else ' pts'}: {v}{'%' if unit == 'pct' else ' pts'} ({tr['why']})")
    return out


def lots_for(premium: float, lot_size: int, sizing: dict, guard: dict, account_file: Path | None = None) -> dict:
    """How many lots to buy. fixed: sizing.lots. capital: whole lots that today's capital buys at the entry premium.
    Capital = today's Groww option-buy balance (saved by the Live page check), else guardrails capital_inr."""
    if sizing.get("mode", "fixed") != "capital":
        n = int(sizing.get("lots", guard.get("default_lots", 1)))
        return {"lots": n, "why": f"fixed {n} lot{'s' if n != 1 else ''}"}
    cap, src = float(guard.get("capital_inr") or 0), "capital in guardrails"
    if account_file and account_file.exists():
        try:
            from datetime import datetime
            from .indicators import IST
            acc = json.loads(account_file.read_text())
            same_day = datetime.fromtimestamp(acc.get("t", 0), IST).date() == datetime.now(IST).date()
            if acc.get("balance") is not None and same_day:
                cap, src = float(acc["balance"]), f"today's {'Dhan' if acc.get('broker') == 'dhan' else 'Groww'} balance"
        except (ValueError, OSError):
            pass
    per_lot = premium * lot_size
    if per_lot <= 0:
        return {"lots": 0, "why": "no premium", "capital": cap}
    fit = int(cap // per_lot)
    mx = int(guard.get("max_lots_per_trade") or 0)
    n = min(fit, mx) if mx else fit
    return {"lots": n, "capital": cap, "per_lot": round(per_lot, 0), "source": src,
            "why": f"capital ₹{cap:,.0f} ({src}) ÷ ₹{per_lot:,.0f} a lot = {cap / per_lot:.2f} → {n} lot{'s' if n != 1 else ''}"
                   + (f" (guardrails max {mx})" if mx and fit > mx else "")}


# ── trailing stop (user, 2026-12-13) ──────────────────────────────────────────────────────────────────────────────
# `exits.trailing` = {enabled, points}: trail by N OPTION points (start N, distance N, step 1, tight N/2). Only for TREND-DAY trades (target
# from the chart / trend rule); a choppy-day trade keeps its fixed target and fixed stop.
# Trailing trade: no exit at the first chart level (T1); the stop follows the premium instead:
#   * once the premium has been `start` pts above entry, the stop moves to entry (no-loss) …
#   * … and then stays `distance` pts under the highest premium, moved up in `step`-pt steps (never down);
#   * after T1 is reached it tightens to `tight` pts under the high, to lock in most of a big move.
#   * hard ceiling = the trend `trend_max` (also the target Groww's OCO holds on a live trade); 15:00 square-off as usual.
TRAIL_DEFAULT = {"enabled": False, "points": 10}


def trail_cfg(ex: dict) -> dict:
    """One number in the settings: trail by N option points → start N (no-loss), distance N, step 1, after T1 N/2."""
    tc = {**TRAIL_DEFAULT, **(ex.get("trailing") or {})}
    n = float(tc.get("points") or 10)
    return {"enabled": bool(tc["enabled"]), "points": tc.get("points", 10), "start": tc.get("start", n),
            "distance": tc.get("distance", n), "step": tc.get("step", 1), "tight": tc.get("tight", max(round(n / 2, 1), 1))}


def trail_apply(plan_: dict, entry: float, ex: dict) -> dict:
    """Turn a trend-day plan into a trailing plan (T1 kept as the tighten point, target = the trend ceiling)."""
    tc = trail_cfg(ex)
    if not tc["enabled"] or plan_["target_kind"] == "normal":
        return plan_
    tg = ex.get("target") or {}
    cap = _amount(entry, tg.get("unit", "pct"), tg.get("trend_max", 60))
    t1 = plan_["target_pts"]
    return {**plan_, "target_pts": max(cap, t1), "t1_pts": t1,
            "trail": {k: float(tc[k]) for k in ("start", "distance", "step", "tight")},
            "target_why": plan_["target_why"] + f" · TRAILING stop {tc['distance']:g} pts: no-loss after +{tc['start']:g}, then "
                          f"{tc['distance']:g} pts under the high, {tc['tight']:g} after T1 +{t1:.1f}; ceiling +{max(cap, t1):.1f}"}


# ── step stop (user, 2026-12-15) ──────────────────────────────────────────────────────────────────────────────────
# `exits.step_stop` = {enabled, points 15}: only for trades whose target came from the trend-day rule (chart level /
# trend target, i.e. bigger than the fixed one); fixed-target trades (scalp, indicator setup, normal days) are untouched.
# Every +15 option pts the premium has reached, the stop rises 15: +15 → stop at the buy price, +30 → +15, +45 → +30 …
# The target stays the chart target. 135-day test: ₹1,00,504 → ₹1,07,800/lot, both halves better.
STEP_DEFAULT = {"enabled": False, "points": 15}


def step_apply(plan_: dict, entry: float, ex: dict) -> dict:
    sc = {**STEP_DEFAULT, **(ex.get("step_stop") or {})}
    tg = ex.get("target") or {}
    fixed = _amount(entry, tg.get("unit", "pct"), tg.get("normal", 25))
    if not sc["enabled"] or plan_.get("trail") or plan_["target_kind"] == "normal" or plan_["target_pts"] <= fixed + 0.01:
        return plan_  # only a target BIGGER than the fixed one (trend day with no chart level → +25 → fixed stop)
    n = float(sc["points"])
    return {**plan_, "trail": {"mode": "step", "points": n},
            "target_why": plan_["target_why"] + f" · stop steps up {n:g} pts for every +{n:g} (buy price at +{n:g})"}


def trail_update(p: dict, high: float) -> float | None:
    """New stop for an open trailing trade after the premium reached `high` (None = unchanged)."""
    tr = p.get("trail")
    if not tr:
        return None
    e = p["entry_premium"]
    peak = max(p.get("trail_peak") or e, high)
    p["trail_peak"] = round(peak, 2)
    if tr.get("mode") == "step":
        m = int((peak - e) // tr["points"])
        want = round(e + tr["points"] * (m - 1), 2) if m >= 1 else None
        return want if want is not None and want > p["sl_premium"] else None
    if peak - e < tr["start"]:
        return None
    t1 = p.get("t1_premium")
    dist = tr["tight"] if t1 and peak >= t1 else tr["distance"]
    want = max(e, peak - dist)
    step = tr["step"] or 1
    want = round(e + int((want - e) / step) * step, 2)
    if want > p["sl_premium"]:
        return want
    return None
