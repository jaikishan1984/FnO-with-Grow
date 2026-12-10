"""Premium pulse (user, 2026-12-09: "watch how the ITM call and put premiums move with the spot").

Every 2 s the desk notes NIFTY spot and the premiums of the 3 nearest ITM CALLs (strikes below spot) and the 3 nearest
ITM PUTs (strikes above spot). Over the last 1 / 5 / 15 minutes it compares the same contracts' premiums:
  CALL premiums rising steadily while PUT premiums fall  → CALL side in control (and vice versa)
  neither side moving                                     → premiums stuck: choppy
DISPLAY ONLY: Groww keeps no history of option premiums at this resolution, so this could not be backtested.
Every sample is saved to data/pulse/<date>.jsonl so it can be tested after a few weeks of live days.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .indicators import IST

DIR = Path(__file__).resolve().parent.parent / "data" / "pulse"
EVERY = 2           # seconds between samples (user: refresh every 2 s)
KEEP = 3 * 3600     # seconds kept in memory
_buf: list[dict] = []
_day: str | None = None


def _path(day: str) -> Path:
    return DIR / f"{day}.jsonl"


def pulse_symbols(chain: dict | None, n: int = 3) -> set[str]:
    """Symbols of the n nearest ITM CALLs and PUTs, so the 2-second price refresh keeps them fresh."""
    if not chain or not chain.get("rows") or not chain.get("spot"):
        return set()
    spot = chain["spot"]
    ce = sorted((r for r in chain["rows"] if r["strike"] <= spot), key=lambda r: -r["strike"])[:n]
    pe = sorted((r for r in chain["rows"] if r["strike"] > spot), key=lambda r: r["strike"])[:n]
    return {r["CE"]["symbol"] for r in ce if r["CE"].get("symbol")} | {r["PE"]["symbol"] for r in pe if r["PE"].get("symbol")}


def record(chain: dict | None, t: float, save: bool = True) -> None:
    global _day
    if not chain or not chain.get("rows") or not chain.get("spot"):
        return
    day = datetime.fromtimestamp(t, IST).date().isoformat()
    if day != _day:
        _buf.clear()
        _day = day
        if save and _path(day).exists():  # restart mid-day: pick up today's samples
            for line in _path(day).read_text().splitlines():
                try:
                    x = json.loads(line)
                    if x.get("ce") and x.get("pe"):
                        _buf.append(x)
                except ValueError:
                    pass
    if _buf and t - _buf[-1]["t"] < EVERY:
        return
    spot = chain["spot"]
    ce = sorted((r for r in chain["rows"] if r["strike"] <= spot), key=lambda r: -r["strike"])[:3]
    pe = sorted((r for r in chain["rows"] if r["strike"] > spot), key=lambda r: r["strike"])[:3]
    s = {"t": int(t), "spot": round(spot, 2),
         "ce": {str(r["strike"]): r["CE"]["ltp"] for r in ce if r["CE"].get("ltp")},
         "pe": {str(r["strike"]): r["PE"]["ltp"] for r in pe if r["PE"].get("ltp")}}
    if not s["ce"] or not s["pe"]:
        return  # chain still loading (no premiums yet, e.g. the first seconds after a restart)
    _buf.append(s)
    while _buf and t - _buf[0]["t"] > KEEP:
        _buf.pop(0)
    _settle(t)
    if save:
        DIR.mkdir(parents=True, exist_ok=True)
        with _path(day).open("a") as f:
            f.write(json.dumps(s) + "\n")


def _at(t: float) -> dict | None:
    return next((s for s in reversed(_buf) if s["t"] <= t), None)


def _chg(old: dict, new: dict, side: str) -> float | None:
    ks = [k for k in new[side] if k in old[side]]
    return round(sum(new[side][k] - old[side][k] for k in ks) / len(ks), 1) if ks else None


# each timeframe on its own (user, 2026-12-09): sampling step for "steady", move needed for a side, "stuck" band,
# and how long a new reading must hold before the verdict changes (stops the 2-second flicker)
WIN = {1: {"step": 10, "move": 3, "stuck": 1.5, "hold": 10},
       5: {"step": 30, "move": 6, "stuck": 4, "hold": 20},
       15: {"step": 60, "move": 10, "stuck": 6, "hold": 40}}
_stable: dict[int, dict] = {}   # mins → {"side", "since"}
_pending: dict[int, tuple] = {}  # mins → (side, first seen)


def _steady(t0: float, t1: float, side: str, step: int) -> float | None:
    """How steady the move was: net change / total up-and-down travel of the average premium (1 = one-way)."""
    pts, last = [], None
    for s in _buf:  # coarser steps than 2 s: tick noise would make every move look unsteady
        if t0 <= s["t"] <= t1 and (last is None or s["t"] - last >= step or s["t"] == t1):
            pts.append(s)
            last = s["t"]
    path = []
    for a, b in zip(pts, pts[1:]):
        c = _chg(a, b, side)
        if c is not None:
            path.append(c)
    travel = sum(abs(x) for x in path)
    return round(abs(sum(path)) / travel, 2) if travel else None


def _window(mins: int, at: float | None = None) -> dict:
    now = _buf[-1] if at is None else _at(at)
    if not now:
        return {"mins": mins, "ready": False}
    old = _at(now["t"] - 60 * mins)
    if not old or now["t"] - old["t"] < 60 * mins * 0.9:
        return {"mins": mins, "ready": False}
    c = WIN[mins]
    ce, pe = _chg(old, now, "ce"), _chg(old, now, "pe")
    w = {"mins": mins, "ready": True, "spot": round(now["spot"] - old["spot"], 1), "ce": ce, "pe": pe,
         "ce_steady": _steady(old["t"], now["t"], "ce", c["step"]), "pe_steady": _steady(old["t"], now["t"], "pe", c["step"])}
    if ce is None or pe is None:
        w["raw"] = None
    elif abs(ce) < c["stuck"] and abs(pe) < c["stuck"]:
        w["raw"] = "stuck"
    elif ce >= c["move"] and pe <= 0 and (w["ce_steady"] or 0) >= 0.4:
        w["raw"] = "ce"
    elif pe >= c["move"] and ce <= 0 and (w["pe_steady"] or 0) >= 0.4:
        w["raw"] = "pe"
    else:
        w["raw"] = "mixed"
    return w


def _settle(t: float) -> None:
    """Update each timeframe's verdict; a new reading must hold for WIN[m]["hold"] seconds before it replaces the old."""
    for m in WIN:
        raw = _window(m).get("raw")
        st = _stable.get(m)
        if raw is None:
            continue
        if st is None:
            _stable[m] = {"side": raw, "since": t}
        elif raw == st["side"]:
            _pending.pop(m, None)
        elif _pending.get(m, (None,))[0] != raw:
            _pending[m] = (raw, t)
        elif t - _pending[m][1] >= WIN[m]["hold"]:
            _stable[m] = {"side": raw, "since": t}
            _pending.pop(m, None)


NAME = {"ce": "CALL side", "pe": "PUT side", "stuck": "Stuck", "mixed": "Mixed"}


def view(t: float) -> dict | None:
    if len(_buf) < 2:
        return None
    now = _buf[-1]
    wins = []
    for m in WIN:
        w = _window(m)
        st = _stable.get(m) if w["ready"] else None
        w.update(side=st and st["side"], name=st and NAME[st["side"]],
                 since=st and datetime.fromtimestamp(st["since"], IST).strftime("%H:%M:%S"))
        wins.append(w)
    sides = [w["side"] for w in wins]
    if None in sides:
        overall, tone = "Collecting… (needs 15 minutes of premiums)", "idle"
    elif all(x == "ce" for x in sides):
        overall, tone = "ALL GREEN · CALL side on 1, 5 and 15 min", "ce"
    elif all(x == "pe" for x in sides):
        overall, tone = "ALL RED · PUT side on 1, 5 and 15 min", "pe"
    elif all(x in ("stuck", "mixed") for x in sides):
        overall, tone = "NEUTRAL · no side on any timeframe", "chop"
    else:
        overall, tone = "MIXED · the timeframes disagree", "mixed"
    per = {}
    for side in ("ce", "pe"):
        o1, o5 = _at(now["t"] - 60), _at(now["t"] - 300)
        per[side] = [{"strike": k, "ltp": v,
                      "m1": round(v - o1[side][k], 1) if o1 and k in o1[side] and now["t"] - o1["t"] >= 50 else None,
                      "m5": round(v - o5[side][k], 1) if o5 and k in o5[side] and now["t"] - o5["t"] >= 280 else None}
                     for k, v in now[side].items()]
    return {"verdict": overall, "tone": tone, "windows": wins, "spot": now["spot"], "strikes": per,
            "ce": now["ce"], "pe": now["pe"], "at": datetime.fromtimestamp(now["t"], IST).strftime("%H:%M:%S"),
            "note": "Display only: premium history isn't available from Groww, so this isn't backtested yet (saved daily to test later)."}


_file_cache: dict[str, tuple[int, list[dict]]] = {}


def side_at(t: float, mins: int = 5) -> str | None:
    """The pulse reading (ce / pe / stuck / mixed) for the `mins` window ending at time t, from today's saved samples:
    used to review each trade after the fact (user, 2026-12-09). None when the pulse wasn't running then."""
    global _buf
    from .indicators import ist_date
    day = str(ist_date(int(t)))
    path = _path(day)
    if _buf and _buf[0]["t"] <= t - 60 * mins:
        use = _buf
    elif path.exists():
        size = path.stat().st_size
        got = _file_cache.get(day)
        if not got or got[0] != size:
            rows = []
            for line in path.read_text().splitlines():
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if x.get("ce") or x.get("pe"):
                    rows.append(x)
            _file_cache[day] = got = (size, rows)
        use = got[1]
    else:
        return None
    saved, _buf = _buf, use
    try:
        near = _at(t)
        if not near or t - near["t"] > 60:
            return None
        return _window(mins, at=t).get("raw")
    finally:
        _buf = saved


def reset() -> None:
    """New day (user, 2026-12-10: the desk starts blank every morning): forget yesterday's samples in memory."""
    global _day
    _buf.clear()
    _stable.clear()
    _day = None
