"""Sleep gaps (user, 2026-12-09): the desk is ON from the moment it starts with Groww logged in until 6 AM next day,
even while the Mac sleeps. A sleeping Mac runs no code, so on wake the desk catches up from Groww's history:

1. open paper trades are checked against their option's 1-minute candles for the gap: a target or stop hit while
   asleep closes the trade at that price and time (stop first if both in one candle), as does the 15:20 square-off;
2. after the next replay, every trade the rules took inside the gap is adopted as a real, COUNTED paper trade
   (not "missed"), with its replayed entry and result.

A gap = no desk tick for more than GAP seconds during market hours, while the Groww token was valid.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path

from .groww_data import parse_candles
from . import instrument as inst
from .groww_oauth import TOKEN_FILE
from .indicators import IST, ist_date
from .paths import DATA, SECRETS

ROOT = Path(__file__).resolve().parent.parent
ALIVE = DATA / "alive.json"
GAP = 90
NOTE = "taken while the Mac slept (caught up from Groww history on wake)"


def _day_t(t: float, hh: int, mm: int) -> float:
    return datetime.fromtimestamp(t, IST).replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()


def _logged_in_since(t0: float) -> bool:
    """Was the Groww login already valid when the gap began? (a fresh login after the gap = it was disconnected)"""
    try:
        tok = json.loads(TOKEN_FILE.read_text())
    except (OSError, ValueError):
        return False
    got = tok.get("obtained_at", 0)
    exp = tok.get("expires_in")
    return got <= t0 and (not exp or time.time() < got + int(exp))


def check(S: dict, t: float) -> tuple[float, float] | None:
    """Call on every live tick. Returns the gap (start, end) once, when the desk wakes after one."""
    d = str(ist_date(int(t)))
    prev = S.get("alive_at")
    if prev is None:  # restart: the last tick before it, if today
        try:
            prev = json.loads(ALIVE.read_text()).get(d)
        except (OSError, ValueError):
            prev = None
    gap = None
    if prev and t - prev > GAP:
        a, b = max(prev, _day_t(t, *inst.OPEN)), min(t, _day_t(t, *inst.CLOSE))  # this instrument's market hours
        if a < b and _logged_in_since(prev):
            gap = (a, t)
            S.setdefault("gaps", []).append(gap)
    S["alive_at"] = t
    if gap or t - S.get("alive_saved", 0) >= 20:
        ALIVE.parent.mkdir(exist_ok=True)
        ALIVE.write_text(json.dumps({d: t}))
        S["alive_saved"] = t
    return gap


async def close_open_trades(S: dict, gap: tuple[float, float], square_off: str = "15:00",
                            observe_square_off: str = "15:29") -> list[str]:
    """Target / stop / square-off hits on 1-minute option candles while the Mac slept
    (counted trades close at square_off, watched ones after 14:30 at observe_square_off)."""
    desk = S["desk"]
    t0, t1 = gap
    day = str(ist_date(int(t1)))
    done = []
    for p in desk.positions:
        if p["status"] != "open" or p.get("kind") != "paper" or p["opened"] >= t1:
            continue
        so = observe_square_off if p.get("observed") else square_off
        sq = _day_t(t1, int(so[:2]), int(so[3:]))
        try:
            raw = await S["provider"].call_tool("fetch_historical_candle_data", {
                "company_name": p["trading_symbol"], "segment": "FNO", "interval_in_minutes": 1,
                "start_date": day, "end_date": day})
        except Exception:  # noqa: BLE001 — no history: the normal live check takes over
            continue
        for b in sorted(parse_candles(raw), key=lambda x: x["t"]):
            if b["t"] + 60 <= max(t0, p["opened"]) or b["t"] >= t1:
                continue
            hit = None
            if p.get("sl_premium") is not None and p.get("sl_on") == "premium" and b["l"] <= p["sl_premium"]:
                hit = ("stop loss", p["sl_premium"])
            elif p.get("target_premium") is not None and b["h"] >= p["target_premium"]:
                hit = ("target", p["target_premium"])
            elif b["t"] + 60 >= sq:
                hit = (f"square-off {so}", b["c"])
            if hit:
                pts = round(hit[1] - p["entry_premium"], 2)
                p.update(status="closed", closed=b["t"] + 60, exit_premium=hit[1], ltp=hit[1], pnl_pts=pts,
                         pnl_inr=round(pts * p["qty"], 0), exit_reason=f"{hit[0]} (while the Mac slept)")
                desk._j("paper_close", **p)
                done.append(f"{p['contract']}: {hit[0]} at ₹{hit[1]:.2f}")
                break
    return done


def adopt_replay_trades(S: dict) -> list[str]:
    """Replay trades that started inside a sleep gap become real, counted paper trades."""
    gaps, cu, desk = S.get("gaps") or [], S.get("catchup") or {}, S["desk"]
    if not gaps or not cu.get("ready"):
        return []
    added = []
    for x in cu.get("trades", []):
        r = x.get("raw")
        if not r:
            continue
        op = r["opened"]
        if not any(a < op <= b + 60 for a, b in gaps):
            continue
        if any(p["side"] == r["side"] and abs(p["opened"] - op) <= 300 for p in desk.positions):
            continue  # already in the desk
        if any(not p.get("observed") and p["opened"] < op and (p["status"] == "open" or p.get("closed", 0) > op)
               for p in desk.positions):
            continue  # a counted trade was already open then: the desk runs one at a time
        pos = {**r, "id": uuid.uuid4().hex[:8], "kind": "paper", "auto": True, "observed": bool(x.get("observed")), "gap": True,
               "note": NOTE}
        desk.positions.append(pos)
        desk._j("paper_open", **pos)
        added.append(f"{x['buy_time']} {x['contract']}")
    if added:
        desk.positions.sort(key=lambda p: -p.get("opened", 0))
    return added
