"""Premium pulse (user, 2026-12-09: "watch how the ITM call and put premiums move with the spot").

Every ~10 s the desk notes NIFTY spot and the premiums of the 3 nearest ITM CALLs (strikes below spot) and the 3 nearest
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
EVERY = 10          # seconds between samples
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
                    _buf.append(json.loads(line))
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
    _buf.append(s)
    while _buf and t - _buf[0]["t"] > KEEP:
        _buf.pop(0)
    if save:
        DIR.mkdir(parents=True, exist_ok=True)
        with _path(day).open("a") as f:
            f.write(json.dumps(s) + "\n")


def _at(t: float) -> dict | None:
    return next((s for s in reversed(_buf) if s["t"] <= t), None)


def _chg(old: dict, new: dict, side: str) -> float | None:
    ks = [k for k in new[side] if k in old[side]]
    return round(sum(new[side][k] - old[side][k] for k in ks) / len(ks), 1) if ks else None


def _steady(t0: float, t1: float, side: str) -> float | None:
    """How steady the move was: net change / total up-and-down travel of the average premium (1 = one-way)."""
    pts = [s for s in _buf if t0 <= s["t"] <= t1]
    path = []
    for a, b in zip(pts, pts[1:]):
        c = _chg(a, b, side)
        if c is not None:
            path.append(c)
    travel = sum(abs(x) for x in path)
    return round(abs(sum(path)) / travel, 2) if travel else None


def view(t: float) -> dict | None:
    if len(_buf) < 2:
        return None
    now = _buf[-1]
    wins = []
    for mins in (1, 5, 15):
        old = _at(now["t"] - 60 * mins)
        if not old or now["t"] - old["t"] < 60 * mins - 30:
            wins.append({"mins": mins, "ready": False})
            continue
        wins.append({"mins": mins, "ready": True, "spot": round(now["spot"] - old["spot"], 1),
                     "ce": _chg(old, now, "ce"), "pe": _chg(old, now, "pe"),
                     "ce_steady": _steady(old["t"], now["t"], "ce"), "pe_steady": _steady(old["t"], now["t"], "pe")})
    w = next((x for x in reversed(wins) if x["ready"] and x["ce"] is not None and x["pe"] is not None), None)
    if not w:
        verdict, tone = "Collecting premiums… (needs a few minutes)", "idle"
    else:
        ce, pe, m = w["ce"], w["pe"], w["mins"]
        if abs(ce) < 4 and abs(pe) < 4:
            verdict, tone = f"Premiums stuck on both sides for {m} min (CALL {ce:+.1f}, PUT {pe:+.1f}): choppy, no momentum", "chop"
        elif ce >= 6 and pe <= 0 and (w["ce_steady"] or 0) >= 0.4:
            verdict, tone = f"CALL premiums rising steadily ({ce:+.1f} in {m} min) while PUTs fall ({pe:+.1f}): CALL side in control", "ce"
        elif pe >= 6 and ce <= 0 and (w["pe_steady"] or 0) >= 0.4:
            verdict, tone = f"PUT premiums rising steadily ({pe:+.1f} in {m} min) while CALLs fall ({ce:+.1f}): PUT side in control", "pe"
        else:
            verdict, tone = f"Mixed: CALL {ce:+.1f}, PUT {pe:+.1f} in {m} min: no clear side yet", "mixed"
    return {"verdict": verdict, "tone": tone, "windows": wins, "spot": now["spot"],
            "ce": now["ce"], "pe": now["pe"], "at": datetime.fromtimestamp(now["t"], IST).strftime("%H:%M:%S"),
            "note": "Display only: premium history isn't available from Groww, so this isn't backtested yet (saved daily to test later)."}
