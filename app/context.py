"""Trade quality from the market's recent behaviour (user, 2026-12-09): every trade still follows the rules, but the
desk says whether it is a STRONG, NORMAL or WEAK trade from what NIFTY did before the entry.

Tested on 60 Groww days (research/context.py), current rules, win = +20 before −20 option pts:
  trending = NIFTY's net move ≥ 25% of the window's high–low range (either direction)
  STRONG  last 1 hour AND whole day so far trending ........ 23/27 = 85% won
  NORMAL  one of the two trending .......................... 9/13 = 69%
  WEAK    both choppy ....................................... 2/4  = 50%
The 2-hour and 3-hour windows are shown for context; on their own they did not separate wins from losses.
Direction (with or against the trade) did NOT help: the setups buy dips, so a counter-move before entry is normal.
"""
from __future__ import annotations

from .indicators import ist_date

TRENDING = 0.25


def _win(bars: list[dict], n: int | None) -> dict:
    b = bars if not n else bars[-n:]
    net = b[-1]["c"] - b[0]["o"]
    rng = max(x["h"] for x in b) - min(x["l"] for x in b)
    eff = abs(net) / rng if rng else 0.0
    return {"net": round(net, 1), "range": round(rng, 1), "eff": round(eff, 2), "trending": eff >= TRENDING,
            "candles": len(b)}


def _txt(name: str, w: dict) -> str:
    mood = ("trending " + ("up" if w["net"] > 0 else "down")) if w["trending"] else "choppy"
    return f"{name}: {mood} ({w['net']:+.0f} pts in a {w['range']:.0f}-pt range, {w['eff']:.0%})"


def trade_context(bars_5m: list[dict], bar_time: int, side: str) -> dict | None:
    """Label for a signal on the 5-min candle starting at `bar_time` (uses that day's candles up to and including it)."""
    day = ist_date(bar_time)
    bars = [b for b in bars_5m if ist_date(b["t"]) == day and b["t"] <= bar_time]
    if len(bars) < 3:
        return None
    h1, h2, h3, d = _win(bars, 12), _win(bars, 24), _win(bars, 36), _win(bars, None)
    n = h1["trending"] + d["trending"]
    label = "STRONG" if n == 2 else "WEAK" if n == 0 else "NORMAL"
    name = "CALL" if side == "CE" else "PUT"
    head = {"STRONG": f"💪 STRONG trade: NIFTY has been trending, the {name} has a good chance (tested 85%).",
            "NORMAL": "NORMAL trade: mixed market, part trending and part choppy (tested 69%).",
            "WEAK": "⚠️ WEAK trade: taken because the rules passed, but the market has been choppy. "
                    "High chance of a loss (tested 50%)."}[label]
    return {"label": label, "headline": head, "tested": {"STRONG": 85, "NORMAL": 69, "WEAK": 50}[label],
            "lines": [_txt("Last 1 hour", h1), _txt("Whole day so far", d), _txt("Last 2 hours", h2), _txt("Last 3 hours", h3)],
            "h1": h1, "h2": h2, "h3": h3, "day": d}
