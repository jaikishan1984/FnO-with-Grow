"""Which instrument this desk trades (user, 2026-12-11: NIFTY, BANK NIFTY, SENSEX and NATURAL GAS, same rules).

The gateway runs one desk process per instrument with env DESK_INSTRUMENT (default NIFTY); everything that differs per
instrument lives in config/instruments.yaml and is read here:
  - Groww tool arguments (index candles, futures candles, OI analysis symbol, spot quote)
  - contract ids: NIFTY keeps its verified formula; the others come from Groww's instrument list (instrument.csv)
    because their formats differ (BANKNIFTY26DEC64300CE monthly, SENSEX26D1784400CE weekly, MCX_NATURALGAS23DEC26370CE)
  - point scaling: the rules are written in NIFTY points; every point value is × `scale`
  - display: the word NIFTY in pages and API text is shown as this instrument's name
With DESK_INSTRUMENT unset (or NIFTY) nothing changes: scale 1, same symbols, same text.
"""
from __future__ import annotations

import copy
import csv
import io
import os
import re
from datetime import date, datetime

import yaml

from .indicators import IST
from .paths import ROOT

ORDER = ["NIFTY", "BANKNIFTY", "SENSEX", "NATURALGAS"]
ALL: dict = yaml.safe_load((ROOT / "config" / "instruments.yaml").read_text()) or {}
KEY = (os.environ.get("DESK_INSTRUMENT") or "NIFTY").upper()
if KEY not in ALL:
    KEY = "NIFTY"
I: dict = ALL[KEY]
NAME, SHORT = I["name"], I["short"]
SCALE = float(I.get("scale", 1))
IS_NIFTY = KEY == "NIFTY"
MCX = I.get("exchange") == "MCX"
PACE = float(I.get("pace", 1))
OI_RULES = bool(I.get("oi_rules", True))
# market hours and the rules' times (user, 2026-12-11: Natural Gas runs the full MCX day; NSE/BSE keep NIFTY's)
HOURS = {"open": "09:15", "close": "15:30", "range_minutes": 20, "first_entry": "09:25", "last_entry": "14:45",
         "square_off": "15:15", "observe_until": "15:20", "observe_square_off": "15:29", "first_hour_end": "10:30",
         **(I.get("hours") or {})}
OWN_HOURS = bool(I.get("hours"))


def hm(s: str) -> tuple[int, int]:
    return int(s[:2]), int(s[3:5])


OPEN, CLOSE = hm(HOURS["open"]), hm(HOURS["close"])


EXCH = {"label": I.get("exchange", ""), "open": HOURS["open"], "close": HOURS["close"], **(I.get("exchange_hours") or {})}


def _ampm(s: str) -> str:
    h, m = hm(s)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


PREOPEN_MIN = 15


def session(t: float) -> dict:
    """User, 2026-12-11: the exchange's trading hours and whether the instrument can be traded right now."""
    from datetime import timedelta
    n = datetime.fromtimestamp(t, IST)
    exp = expiry()
    exp_day = bool(exp and exp == n.date() and EXCH.get("expiry_close"))
    close = EXCH["expiry_close"] if exp_day else EXCH["close"]
    now = (n.hour, n.minute)
    is_open = n.weekday() < 5 and hm(EXCH["open"]) <= now < hm(close)
    oh, om = hm(EXCH["open"])
    d = n.date() + timedelta(days=0 if n.weekday() < 5 and now < (oh, om) else 1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    nxt = datetime(d.year, d.month, d.day, oh, om, tzinfo=IST)          # the next opening (today, tomorrow or Monday)
    # user, 2026-12-11: Start/Stop/Paper/Live only from PREOPEN_MIN before the open until the close; off hours = nothing to do
    pre = not is_open and 0 < (nxt - n).total_seconds() <= PREOPEN_MIN * 60
    # user, 2026-12-11: always the day AND date ("Monday 14 Dec"), never just a time, so nobody wonders which day
    day = f"{d:%A} {d.day} {d:%b}"
    when = f"today, {day}" if d == n.date() else f"tomorrow, {day}" if d == n.date() + timedelta(days=1) else day
    if is_open:
        status = f"Open now · closes {_ampm(close)}" + (" today (expiry day)" if exp_day else "")
    elif pre:
        status = f"Opens in {-int(-(nxt - n).total_seconds() // 60)} min ({_ampm(EXCH['open'])}) · get ready"
    else:
        status = f"Off hours · market opens {when}, {_ampm(EXCH['open'])}"
    unlock = nxt - timedelta(minutes=PREOPEN_MIN)
    hours = f"{_ampm(EXCH['open'])} – {_ampm(EXCH['close'])}"
    note = EXCH.get("note") or (f"an index contract stops at {_ampm(EXCH['expiry_close'])} on its expiry day" if EXCH.get("expiry_close") else "")
    desk = f"entries {_ampm(HOURS['first_entry'])} – {_ampm(HOURS['last_entry'])}, every trade closed by {_ampm(HOURS['square_off'])}"
    return {"open": is_open, "exchange": EXCH["label"], "hours": hours, "note": note, "status": status, "desk": desk,
            "expiry_day": exp_day, "holidays_checked": False,
            # user, 2026-12-13: Start/Stop trading and Paper/Live are ALWAYS available (also at night, to test the Groww Live
            # connection before the next day). Was: only from PREOPEN_MIN before the open (2026-12-11). No trade is taken off
            # hours anyway: entries follow the rules' session times.
            "can_trade": True, "market_can_trade": is_open or pre,
            "phase": "open" if is_open else "preopen" if pre else "closed", "opens_ts": nxt.timestamp(),
            "opens_label": f"{when}, {_ampm(EXCH['open'])}", "unlock_label": f"{when}, {_ampm(unlock.strftime('%H:%M'))}",
            "opens_day": day, "opens_time": _ampm(EXCH["open"]), "unlock_time": _ampm(unlock.strftime("%H:%M")),
            "closes_label": _ampm(close), "weekend": (d - n.date()).days > 1 or n.weekday() >= 5}


def plus(s: str, minutes: int) -> str:
    h, m = hm(s)
    t = h * 60 + m + minutes
    return f"{t // 60:02d}:{t % 60:02d}"


def hour_slots() -> list[tuple[str, str]]:
    """The hourly tiles after the first-hour tile, up to the close (NIFTY: 10:30–11:30 … 14:30–15:30)."""
    out, a = [], HOURS["first_hour_end"]
    while a < HOURS["close"]:
        b = min(plus(a, 60), HOURS["close"])
        out.append((a, b))
        a = b
    return out


def label(s: str) -> str:
    """09:00 → 9:00"""
    return s[1:] if s.startswith("0") else s


CSV_URL = os.environ.get("GROWW_INSTRUMENTS_URL", "https://growwapi-assets.groww.in/instruments/instrument.csv")
CSV_DIR = ROOT / "data" / "instruments"   # one shared copy for every desk (22 MB a day)


def keys() -> list[str]:
    """Instruments whose desk runs (user, 2026-12-13: `enabled: false` in instruments.yaml = paused, NIFTY only for now)."""
    return [k for k in ORDER if k in ALL and ALL[k].get("enabled", True)]


def paused() -> list[str]:
    """Instruments kept in instruments.yaml but switched off (shown greyed on the home page, no desk started)."""
    return [k for k in ORDER if k in ALL and not ALL[k].get("enabled", True)]


# ── the same rules, in this instrument's points ─────────────────────────────────────────────────────────────────
POINT_OPERANDS = {"room_up", "room_down", "body", "sup_dist", "res_dist"}           # setup conditions measured in index points
POINT_KEYS = {
    "opening": ["min_body_points"],
    "chain": ["near_points", "breakout_points", "room_points", "max_move_for_target", "max_itm_points"],
    "exits": ["premium_target_points", "index_target_points", "index_move_for_target", "premium_sl_points",
              "index_sl_points", "sl_buffer_points", "min_sl_points", "max_sl_points"],
    "manage": ["extend_target_points", "early_exit_max_gain"],
}


def pts(v: float) -> float:
    x = v * SCALE
    return round(x, 2) if abs(x) < 10 else round(x, 1)


def _hours(r: dict) -> None:
    """Move every time in the rules onto this instrument's day (setups keep their own `until` unless it was the last entry)."""
    H = HOURS
    sess = r.setdefault("session", {})
    old_last = sess.get("no_entry_after")
    sess.update(no_entry_before=H["first_entry"], no_entry_after=H["last_entry"], observe_until=H["observe_until"],
                observe_square_off=H["observe_square_off"])
    for s in r.get("setups") or []:
        if s.get("until") == old_last:
            s["until"] = H["last_entry"]
    r.setdefault("exits", {})["square_off"] = H["square_off"]
    r["orb_minutes"] = int(H["range_minutes"])
    oh, om = OPEN
    fh, fm = hm(H["first_hour_end"])
    cc = r.setdefault("choppy_day", {})
    cc.update(candles=((fh * 60 + fm) - (oh * 60 + om)) // 5, at=H["first_hour_end"])
    r.setdefault("day_bias", {})["at"] = plus(H["open"], 15)


def rules(r: dict) -> dict:
    if IS_NIFTY:
        return r
    r = copy.deepcopy(r)
    if OWN_HOURS:
        _hours(r)
    for sec, ks in POINT_KEYS.items():
        d = r.get(sec) or {}
        for k in ks:
            if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool):
                d[k] = pts(d[k])
    ex = r.get("exits") or {}
    if isinstance(ex.get("sl"), dict) and ex["sl"].get("unit") == "points":   # S05 stop/target in option points (pct needs no scale)
        ex["sl"]["value"] = pts(ex["sl"]["value"])
    tg = ex.get("target") if isinstance(ex.get("target"), dict) else {}
    if tg.get("unit") == "points":
        for k in ("normal", "trend", "trend_min", "trend_max", "trend_no_level"):
            if isinstance(tg.get(k), (int, float)) and not isinstance(tg.get(k), bool):
                tg[k] = pts(tg[k])
    p = (r.get("chain") or {}).get("pcr") or {}
    if isinstance(p.get("scalp_points"), (int, float)):
        p["scalp_points"] = pts(p["scalp_points"])
    for s in r.get("setups") or []:
        for c in s.get("all") or []:
            if c.get("a") in POINT_OPERANDS and isinstance(c.get("b"), (int, float)):
                c["b"] = pts(c["b"])
    r.setdefault("option", {})["strike_step"] = I["strike_step"]
    r["underlying"] = SHORT
    r["instrument"] = {"key": KEY, "name": NAME, "scale": SCALE, "oi_rules": OI_RULES}
    return r


def guard(g: dict) -> dict:
    if IS_NIFTY:
        return g
    g = dict(g)
    if OWN_HOURS:
        g["square_off_at"] = HOURS["square_off"]
    if lot_size():
        g["lot_size"] = lot_size()
    if I.get("max_premium_per_unit_inr"):
        g["max_premium_per_unit_inr"] = I["max_premium_per_unit_inr"]
    return g


def tools(t: dict) -> dict:
    """config/groww_tools.yaml with this instrument's names."""
    if IS_NIFTY:
        return t
    t = copy.deepcopy(t)
    for k, spec in (("candles", I["candles"]), ("futures_candles", I["futures"])):
        if t.get(k):
            t[k]["args"] = {**(t[k].get("args") or {}), **spec}
    if t.get("oi_analysis"):
        t["oi_analysis"]["args"] = {**(t["oi_analysis"].get("args") or {}), "symbol": I.get("oi_symbol")}
    if t.get("ltp"):
        t["ltp"]["args"] = {**(t["ltp"].get("args") or {}), "segment": I["segment"], "query_type": "fno"}
    return t


# ── Groww's instrument list: exact contract ids, lot size, expiries ─────────────────────────────────────────────
_C: dict = {"day": None, "opt": {}, "tok": {}, "exp": [], "fut": [], "lot": None}


def _today() -> str:
    return str(datetime.now(IST).date())


def _parse(text: str) -> None:
    opt, tok, exps, fut, lots = {}, {}, set(), [], {}
    for x in csv.DictReader(io.StringIO(text)):
        if x.get("underlying_symbol") != SHORT or x.get("exchange") != I["exchange"]:
            continue
        typ, ts = x.get("instrument_type"), x.get("trading_symbol")
        e = (x.get("expiry_date") or "")[:10]
        if typ in ("CE", "PE"):
            opt[(e, round(float(x.get("strike_price") or 0), 2), typ)] = ts
            exps.add(e)
            lots.setdefault(e, int(float(x.get("lot_size") or 0) or 0) or None)
        elif typ == "FUT":
            fut.append((e, ts))
        if x.get("exchange_token"):
            tok[str(x["exchange_token"])] = ts
    today = _today()
    near = min((e for e in exps if e >= today), default=None)
    lot = lots.get(near)
    _C.update(day=today, opt=opt, tok=tok, exp=sorted(e for e in exps if e >= today), fut=sorted(f for f in fut if f[0] >= today),
              lot=lot)


async def ensure_csv() -> None:
    """Load (download once a day) Groww's instrument list. NIFTY doesn't need it for data."""
    if IS_NIFTY or _C["day"] == _today():
        return
    import asyncio

    import httpx
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    f = CSV_DIR / f"{_today()}.csv"
    if not f.exists():
        async with httpx.AsyncClient(timeout=90) as c:
            r = await c.get(CSV_URL)
            r.raise_for_status()
        tmp = f.with_suffix(".part")
        tmp.write_text(r.text)
        tmp.replace(f)
        for old in CSV_DIR.glob("*.csv"):
            if old != f:
                old.unlink(missing_ok=True)
    await asyncio.to_thread(lambda: _parse(f.read_text()))


def load_cached() -> None:
    """At start: use today's instrument list if it is already on disk (so lot size is right before the first tick)."""
    f = CSV_DIR / f"{_today()}.csv"
    if not IS_NIFTY and f.exists() and _C["day"] != _today():
        _parse(f.read_text())


def lot_size() -> int | None:
    return _C["lot"]


def expiry() -> date | None:
    """Nearest option expiry (from Groww's list, so holidays and monthly/weekly are right)."""
    return date.fromisoformat(_C["exp"][0]) if _C["exp"] else None


def near_future() -> str | None:
    """MCX options settle into the futures month after them: the first future expiring on/after the option expiry."""
    e = _C["exp"][0] if _C["exp"] else ""
    return next((ts for fe, ts in _C["fut"] if fe >= e), _C["fut"][0][1] if _C["fut"] else None)


def contract_symbol(expiry_: date, strike: float, side: str) -> str:
    if IS_NIFTY:
        from .groww_data import MONTH_CODE
        return f"NIFTY{expiry_:%y}{MONTH_CODE[expiry_.month]}{expiry_:%d}{int(strike)}{side}"
    ts = _C["opt"].get((expiry_.isoformat(), round(float(strike), 2), side))
    return ts or f"{SHORT}-{expiry_:%d%b}-{int(strike)}{side}"   # not listed: never matches a Groww quote


def query_id(ts: str) -> str:
    """What Groww's get_ltp / greeks search wants for a contract (MCX ids carry an MCX_ prefix)."""
    return f"MCX_{ts}" if MCX and not ts.startswith("MCX_") else ts


def symbol_of(v: dict) -> str | None:
    """The trading symbol behind a get_ltp result (MCX results carry the exchange token instead)."""
    s = str(v.get("symbol") or "")
    if MCX:
        return _C["tok"].get(s) or s.removeprefix("MCX_")
    return s


def spot_call() -> tuple[dict, callable]:
    """get_ltp arguments for the live spot, and how to pick it out of the answer."""
    sp = I["spot"]
    if sp.get("near_future"):
        ts = near_future()
        args = {"segment": sp["segment"], "query_type": sp["query_type"], "search_queries": [query_id(ts)] if ts else []}
        return args, lambda res: next((v for v in res.values() if symbol_of(v) == ts), None)
    args = {"segment": sp["segment"], "query_type": sp["query_type"], "search_queries": [sp["query"]]}
    if sp.get("key_has"):
        return args, lambda res: next((v for k, v in res.items() if sp["key_has"] in k), None)
    return args, lambda res: next((v for v in res.values() if v.get("symbol") == sp["symbol"]), None)


# ── no OI analysis / greeks (MCX): IV and greeks from the premium (Black-Scholes) ──────────────────────────────
def implied(price: float, spot: float, k: float, yrs: float, side: str) -> dict | None:
    from .groww_data import _bs
    if not price or not spot or yrs <= 0:
        return None
    intrinsic = max(0.0, spot - k) if side == "CE" else max(0.0, k - spot)
    if price <= intrinsic + 0.01:
        return None
    lo, hi = 0.01, 5.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if _bs(spot, k, yrs, mid, side)["price"] > price:
            hi = mid
        else:
            lo = mid
    iv = (lo + hi) / 2
    g = _bs(spot, k, yrs, iv, side)
    return {"iv": round(iv * 100, 2), "delta": round(g["delta"], 4), "theta": round(g["theta"], 4),
            "gamma": round(g["gamma"], 6), "vega": round(g["vega"], 4)}


def years_to(expiry_: date, now: float) -> float:
    end = datetime(expiry_.year, expiry_.month, expiry_.day, 23, 30 if MCX else 15, tzinfo=IST).timestamp()
    if not MCX:
        end += 30 * 60
    return max(end - now, 60) / (365 * 86400)


# ── display: "NIFTY" → this instrument's name in text the desk serves ───────────────────────────────────────────
_WORD = re.compile(rb"(?<![A-Za-z0-9_\-])(?<!BANK )NIFTY(?![A-Za-z0-9_])")


def show(body: bytes) -> bytes:
    return body if IS_NIFTY else _WORD.sub(NAME.encode(), body)


def info() -> dict:
    return {"key": KEY, "name": NAME, "short": SHORT, "scale": SCALE, "oi_rules": OI_RULES, "exchange": I["exchange"],
            "tested": IS_NIFTY, "lot_size": lot_size(), "expiry": str(expiry()) if expiry() else None,
            "hours": {**HOURS, **{k: label(HOURS[k]) for k in ("open", "close", "first_entry", "last_entry", "square_off",
                                                               "observe_until", "observe_square_off", "first_hour_end")},
                      "opening_end": label(plus(HOURS["open"], 15)), "range_end": label(plus(HOURS["open"], int(HOURS["range_minutes"])))}}

