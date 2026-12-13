"""Catch-up: replay today from 9:15 as if the desk had been running all day.

Everything comes from Groww:
- NIFTY 5m/15m index candles (fetch_historical_candle_data, segment INDEX), the same as the live desk;
- each option contract's own 5m candles (fetch_historical_candle_data, segment FNO, exact contract id), so
  entry and exit premiums are real traded prices, not estimates.

Groww keeps no intraday history of OI / PCR / IV, so the option-chain rules (R4–R7) are judged with the
LATEST snapshot, and delta/theta per bar are recomputed from the latest IV (Black-Scholes). Each result
carries these assumptions so the dashboard can say so.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime

from .groww_data import TF_SECONDS, _bs, parse_candles, trading_symbol
from . import instrument as inst
from .indicators import IST, ist_date
from .rules import Engine
from . import exits
from .trading import Desk, moves

_hist: dict[str, tuple[float, dict[int, dict]]] = {}  # symbol -> (fetched_at, {bar_start: candle})

ASSUMPTIONS = [
    "Index candles and option prices are Groww's real 5-min history for today.",
    "Groww keeps no history of OI / PCR / IV, so the option-chain rules (R4–R7) use the latest snapshot.",
    "Entries at the option's 5-min close on the signal candle; target/stop checked on each candle's high/low "
    "(stop assumed first if both touched).",
    "Your guardrails apply as if the desk had run all day; the kill switch is ignored here.",
]


def option_bars(sym: str) -> list[dict]:
    """Today's 5-min candles of one option contract, from the replay's cache (the live desk's chart target uses it)."""
    got = _hist.get(sym)
    return sorted(got[1].values(), key=lambda b: b["t"]) if got else []


async def _fetch(call_tool, sym: str, day: str, now: float) -> dict[int, dict]:
    got = _hist.get(sym)
    if got and now - got[0] < 240:
        return got[1]
    raw = await call_tool("fetch_historical_candle_data", {"company_name": sym, "segment": "FNO",
                                                           "interval_in_minutes": 5, "start_date": day, "end_date": day})
    bars = {b["t"]: b for b in parse_candles(raw)}
    _hist[sym] = (now, bars)
    return bars


def _chain_at(chain_now: dict, spot: float, t: float, hist: dict[str, dict[int, dict]], bar_t: int) -> dict:
    """The latest chain with this candle's spot, this candle's option closes and re-derived greeks."""
    ch = copy.deepcopy(chain_now)
    exp = datetime.fromisoformat(ch["expiry"]).replace(hour=inst.CLOSE[0], minute=inst.CLOSE[1], tzinfo=IST).timestamp()
    yrs = max(exp - t, 300) / (365 * 86400)
    ch.update(spot=spot, atm=None, asof=t)
    with_iv = [(r["strike"], r[sd]["iv"]) for r in ch["rows"] for sd in ("CE", "PE") if r[sd].get("iv")]
    for r in ch["rows"]:
        for sd in ("CE", "PE"):
            leg = r[sd]
            c = hist.get(leg.get("symbol") or "", {}).get(bar_t)
            leg["ltp"] = c["c"] if c else None
            # Groww gives greeks for ATM±4 only: other strikes borrow the nearest strike's IV
            iv = leg.get("iv") or (min(with_iv, key=lambda x: abs(x[0] - r["strike"]))[1] if with_iv else None)
            if c and iv:
                leg["iv"] = iv
                g = _bs(spot, r["strike"], yrs, iv / 100, sd)
                leg.update(delta=g["delta"], theta=g["theta"])
    return ch


async def run(call_tool, candles: dict, chain_now: dict, rules: dict, guard: dict, now: float,
              live_since: float | None, auto_take) -> dict:
    day = ist_date(int(now))
    chain_now = copy.deepcopy(chain_now)
    c5 = candles["5m"]
    today = [i for i, b in enumerate(c5) if ist_date(b["t"]) == day and b["t"] + 300 <= now]
    if not today or not chain_now or not chain_now.get("rows"):
        return {"ready": False, "why": "waiting for today's first closed 5-min candle and the option chain"}
    lo = min(c5[i]["l"] for i in today) - 200
    hi = max(c5[i]["h"] for i in today) + 200
    exp = datetime.fromisoformat(chain_now["expiry"]).date()
    for r in chain_now["rows"]:
        for sd in ("CE", "PE"):
            r[sd].setdefault("symbol", None)
            r[sd]["symbol"] = r[sd]["symbol"] or trading_symbol(exp, r["strike"], sd)
    syms = [r[sd]["symbol"] for r in chain_now["rows"] if lo <= r["strike"] <= hi for sd in ("CE", "PE")]
    sem = asyncio.Semaphore(4)

    async def one(s):
        async with sem:
            try:
                return s, await _fetch(call_tool, s, str(day), now)
            except Exception:  # noqa: BLE001 — a missing contract just can't be picked
                return s, {}
    hist = dict(await asyncio.gather(*(one(s) for s in syms)))

    g = {**guard, "mode": "paper", "auto_trade": True, "kill_switch": False}
    desk = Desk(journal_on=False)
    eng = Engine(rules)
    c15 = candles["15m"]
    for i in today:
        bar = c5[i]
        t = bar["t"] + TF_SECONDS["5m"]
        ch = _chain_at(chain_now, bar["c"], t, hist, bar["t"])
        # target / stop on this candle's range first (premium bars), then candle-close exits (R10, 15:20)
        for p in desk.positions:
            if p["status"] != "open" or p["opened"] >= t:
                continue
            ob = hist.get(p["trading_symbol"], {}).get(bar["t"])
            if not ob:
                continue
            sg = 1 if p["side"] == "CE" else -1
            if rules.get("exits", {}).get("mode") == "fixed":  # exits on the NIFTY level; premium = option close
                lo, hi = (bar["l"], bar["h"]) if sg == 1 else (-bar["h"], -bar["l"])
                if p.get("target_on") == "premium" and p.get("sl_on") == "premium":  # both in option points (1:1)
                    hit = ("stop loss", p["sl_premium"]) if ob["l"] <= p["sl_premium"] else \
                          ("target", p["target_premium"]) if ob["h"] >= p["target_premium"] else None
                elif p.get("target_on") == "premium":  # stop first (conservative), then +N option points
                    hit = ("stop loss", ob["c"]) if lo <= sg * p["index_sl"] else \
                          ("target", p["target_premium"]) if ob["h"] >= p["target_premium"] else None
                else:
                    hit = ("stop loss", ob["c"]) if lo <= sg * p["index_sl"] else \
                          ("target", ob["c"]) if hi >= sg * p["index_target"] else None
            else:
                hit = ("stop loss", p["sl_premium"]) if ob["l"] <= p["sl_premium"] else \
                      ("target", p["target_premium"]) if ob["h"] >= p["target_premium"] else None
            if hit and hit[0] == "stop loss" and p.get("trailed"):
                hit = ("trailing stop", hit[1])
            if not hit:  # trailing stop (2026-12-13): stop checked on the low first, then trailed on the candle's high
                new_sl = exits.trail_update(p, ob["h"])
                if new_sl is not None:
                    p.update(sl_premium=new_sl, trailed=True)
            if hit:
                pts = round(hit[1] - p["entry_premium"], 2)
                xs = (p["index_sl"] if hit[0] == "stop loss" and p.get("sl_on") != "premium"
                      else bar["c"] if hit[0] in ("stop loss", "trailing stop") else (bar["h"] if sg == 1 else bar["l"]))
                p.update(status="closed", closed=t, exit_premium=hit[1], exit_reason=hit[0], ltp=hit[1], exit_spot=xs,
                         pnl_pts=pts, pnl_inr=round(pts * p["qty"], 0))
        desk.mark(ch, c5[: i + 1], rules, g, t)
        desk.expire(g, t)
        idx, hits, _ = eng.latest({"5m": c5[: i + 1], "15m": [b for b in c15 if b["t"] + 900 <= t],
                                   "1m": [b for b in candles.get("1m", []) if b["t"] + 60 <= t],
                                   "fut5m": [b for b in candles.get("fut5m", []) if b["t"] + 300 <= t]}, t)
        if idx != i:
            continue
        for h in hits:
            sig = desk.make_signal(h, ch, rules, g, t, c5[: i + 1],
                                   lambda sym: sorted(hist.get(sym, {}).values(), key=lambda b: b["t"]))
            if sig and sig["status"] == "pending":
                auto_take(sig, g, t, desk)
    return summarize(desk, now, live_since)


def _hm(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def _sig_of(sigs: list[dict], p: dict) -> dict | None:
    """The replay signal behind a replay trade (setup, watch reason, indicators, price action) for the trade review."""
    x = min((x for x in sigs if x.get("side") == p["side"] and abs((x.get("close_time") or x.get("created", 0)) - p["opened"]) <= 360),
            key=lambda x: abs((x.get("close_time") or x.get("created", 0)) - p["opened"]), default=None)
    return x and {k: x.get(k) for k in ("setup", "watch_why", "strength", "price_action", "close_time")}


def summarize(desk: Desk, now: float, live_since: float | None) -> dict:
    from .main import charges  # one place for the charges estimate
    allp = list(reversed(desk.positions))
    pos = [p for p in allp if not p.get("observed")]
    obs = [p for p in allp if p.get("observed")]
    sigs = list(reversed(desk.signals))
    def is_missed(ts):
        return live_since is None or ts < live_since
    trades = [{"side": p["side"], "contract": p["contract"], "symbol": p["trading_symbol"], "qty": p["qty"],
               "quality": (p.get("quality") or {}).get("label"),
               "buy_time": _hm(p["opened"]), "buy": p["entry_premium"],
               "sell_time": _hm(p["closed"]) if p["status"] == "closed" else None, "sell": p.get("exit_premium"),
               "ltp": p["ltp"], "reason": p.get("exit_reason"), "pnl_inr": p["pnl_inr"], "status": p["status"],
               "missed": is_missed(p["opened"]), "note": p.get("note"), "observed": bool(p.get("observed")), **moves(p),
               "raw": {k: v for k, v in p.items() if k not in ("checked_to",)},  # full position: adopted after a sleep gap
               "sig": _sig_of(sigs, p)}
              for p in allp]
    not_taken = [{"time": _hm(x["created"]), "side": x["side"], "status": x["status"], "missed": is_missed(x["created"]),
                  "why": "; ".join(x.get("filtered_by") or x.get("blocked_by") or [x.get("skip_reason") or x["status"]])}
                 for x in sigs if x["status"] not in ("approved", "observed")]
    def block(ps):
        gross = round(sum(p["pnl_inr"] for p in ps))
        cost = round(sum(charges(p) for p in ps))
        return {"call_bought": sum(p["side"] == "CE" for p in ps), "call_sold": sum(p["side"] == "CE" and p["status"] == "closed" for p in ps),
                "put_bought": sum(p["side"] == "PE" for p in ps), "put_sold": sum(p["side"] == "PE" and p["status"] == "closed" for p in ps),
                "wins": sum(p["status"] == "closed" and p["pnl_inr"] > 0 for p in ps),
                "losses": sum(p["status"] == "closed" and p["pnl_inr"] <= 0 for p in ps),
                "gross_inr": gross, "charges_inr": cost, "net_inr": gross - cost}
    missed = [p for p in pos if is_missed(p["opened"])]
    return {"ready": True, "from": inst.HOURS["open"], "until": _hm(now), "live_since": _hm(live_since) if live_since else None,
            "all_day": block(pos), "missed": block(missed), "observed": block(obs), "trades": trades, "not_taken": not_taken,
            "assumptions": ASSUMPTIONS}
