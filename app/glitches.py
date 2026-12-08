"""Groww data glitches (user, 2026-12-08): every failed or very slow Groww call is logged, grouped into episodes
(first failure → recovery), kept per day in data/glitches/<date>.json and shown at the bottom of the dashboard."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from .indicators import IST

DIR = Path(__file__).resolve().parent.parent / "data" / "glitches"
NAMES = {"fetch_historical_candle_data": "Candle history", "get_open_interest_analysis": "Option chain (OI, PCR)",
         "get_greeks_for_fno_contract": "Option prices & greeks", "get_ltp": "Live prices", "desk": "Desk update loop"}
IGNORE = ("No valid exact match",)  # a contract that doesn't exist (catch-up probes nearby strikes): not a glitch
SLOW_S = 12.0


class Glitches:
    def __init__(self):
        self.day, self.eps = None, []
        self._load(time.time())

    def _path(self, day):
        return DIR / f"{day}.json"

    def _load(self, t):
        day = str(datetime.fromtimestamp(t, IST).date())
        if day == self.day:
            return
        self.day = day
        p = self._path(day)
        self.eps = json.loads(p.read_text()) if p.exists() else []

    def _save(self):
        DIR.mkdir(parents=True, exist_ok=True)
        self._path(self.day).write_text(json.dumps(self.eps, indent=1))

    def _open(self, key):
        return next((e for e in reversed(self.eps) if e["key"] == key and e["end"] is None), None)

    def fail(self, tool: str, err: str, kind: str = "error"):
        if any(x in err for x in IGNORE):
            return
        t = time.time()
        self._load(t)
        key = f"{tool}:{kind}"
        e = self._open(key)
        if e:
            e.update(count=e["count"] + 1, last=t, error=err[:200])
        else:
            self.eps.append({"key": key, "tool": tool, "what": NAMES.get(tool, tool), "kind": kind,
                             "start": t, "last": t, "end": None, "count": 1, "error": err[:200]})
        self._save()

    def ok(self, tool: str):
        changed = False
        for kind in ("error", "slow"):
            e = self._open(f"{tool}:{kind}")
            if e:
                e["end"] = time.time()
                changed = True
        if changed:
            self._save()

    def wrap(self, call_tool):
        async def logged(name, args):
            t0 = time.time()
            try:
                res = await call_tool(name, args)
            except Exception as ex:  # noqa: BLE001
                self.fail(name, f"{type(ex).__name__}: {ex}")
                raise
            dur = time.time() - t0
            if dur > SLOW_S:
                self.fail(name, f"slow response: {dur:.0f} s", "slow")
            else:
                self.ok(name)
            return res
        return logged

    def view(self) -> list[dict]:
        self._load(time.time())
        hm = lambda x: datetime.fromtimestamp(x, IST).strftime("%H:%M:%S") if x else None  # noqa: E731
        return [{"what": e["what"], "kind": e["kind"], "start": hm(e["start"]), "end": hm(e["end"]),
                 "minutes": round(((e["end"] or time.time()) - e["start"]) / 60, 1), "count": e["count"],
                 "error": e["error"], "open": e["end"] is None} for e in self.eps]
