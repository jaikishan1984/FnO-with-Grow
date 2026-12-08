"""Indicator series over candle lists. Each returns a list aligned to candles (None while warming up)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def ema(vals: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(vals)
    if len(vals) < n:
        return out
    k = 2 / (n + 1)
    e = sum(vals[:n]) / n
    out[n - 1] = e
    for i in range(n, len(vals)):
        e = vals[i] * k + e * (1 - k)
        out[i] = e
    return out


def rsi(vals: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(vals)
    if len(vals) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = vals[i] - vals[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100 - 100 / (1 + ag / al) if al else 100.0
    for i in range(n + 1, len(vals)):
        d = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def atr(c: list[dict], n: int) -> list[float | None]:
    tr = []
    for i, b in enumerate(c):
        pc = c[i - 1]["c"] if i else b["c"]
        tr.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    out: list[float | None] = [None] * len(c)
    if len(c) < n:
        return out
    a = sum(tr[:n]) / n
    out[n - 1] = a
    for i in range(n, len(c)):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


def supertrend_dir(c: list[dict], period: int, mult: float) -> list[int | None]:
    a = atr(c, period)
    out: list[int | None] = [None] * len(c)
    fu = fl = None
    d = 1
    for i, b in enumerate(c):
        if a[i] is None:
            continue
        mid = (b["h"] + b["l"]) / 2
        bu, bl = mid + mult * a[i], mid - mult * a[i]
        pc = c[i - 1]["c"] if i else b["c"]
        fu = bu if fu is None or bu < fu or pc > fu else fu
        fl = bl if fl is None or bl > fl or pc < fl else fl
        if d == 1 and b["c"] < fl:
            d = -1
        elif d == -1 and b["c"] > fu:
            d = 1
        out[i] = d
    return out


def ist_date(t: int):
    return datetime.fromtimestamp(t, IST).date()


def day_levels(c: list[dict], orb_minutes: int) -> dict[str, list[float | None]]:
    """prev_day_high/low and opening-range high/low, aligned to candles."""
    n = len(c)
    out = {k: [None] * n for k in ("prev_day_high", "prev_day_low", "orb_high", "orb_low")}
    by_day: dict = {}
    for i, b in enumerate(c):
        by_day.setdefault(ist_date(b["t"]), []).append(i)
    days = sorted(by_day)
    for di, day in enumerate(days):
        idxs = by_day[day]
        prev = by_day[days[di - 1]] if di else None
        start = c[idxs[0]]["t"]
        orb = [j for j in idxs if c[j]["t"] < start + orb_minutes * 60]
        oh = max(c[j]["h"] for j in orb) if orb else None
        ol = min(c[j]["l"] for j in orb) if orb else None
        for j in idxs:
            if prev:
                out["prev_day_high"][j] = max(c[k]["h"] for k in prev)
                out["prev_day_low"][j] = min(c[k]["l"] for k in prev)
            if c[j]["t"] >= start + orb_minutes * 60:
                out["orb_high"][j], out["orb_low"][j] = oh, ol
    return out


def opening_signal(c: list[dict], first_min: int = 15, second_min: int = 10,
                   min_body: float = 10.0, bar_seconds: int = 300) -> list[int | None]:
    """Rule 3 — opening-candle bias, aligned to (5-min) candles.

    1st candle = first `first_min` minutes (09:15–09:30), 2nd = next `second_min` (09:30–09:40),
    both built from the bars given.
      both green          → +1 (CALL)       both red → −1 (PUT)
      either body < min_body points → 0 all day (no buying/selling pressure)
      opposite colours    → 0 until a bar CLOSES above 1st-candle high (+1) or below its low (−1);
                            the latest break wins.
    Values before the 2nd candle completes are None.
    """
    out: list[int | None] = [None] * len(c)
    by_day: dict = {}
    for i, b in enumerate(c):
        by_day.setdefault(ist_date(b["t"]), []).append(i)
    for idxs in by_day.values():
        start = c[idxs[0]]["t"]
        t1, t2 = start + first_min * 60, start + (first_min + second_min) * 60
        a = [j for j in idxs if c[j]["t"] < t1]
        b = [j for j in idxs if t1 <= c[j]["t"] < t2]
        if not a or not b or c[b[-1]]["t"] + bar_seconds < t2:
            continue
        def candle(js):
            return {"o": c[js[0]]["o"], "c": c[js[-1]]["c"],
                    "h": max(c[j]["h"] for j in js), "l": min(c[j]["l"] for j in js)}
        k1, k2 = candle(a), candle(b)
        small = abs(k1["c"] - k1["o"]) < min_body or abs(k2["c"] - k2["o"]) < min_body
        g1, g2 = k1["c"] > k1["o"], k2["c"] > k2["o"]
        state = 0 if small else (1 if g1 and g2 else -1 if not g1 and not g2 else 0)
        mixed = not small and g1 != g2
        for j in idxs:
            if c[j]["t"] + bar_seconds < t2:
                continue  # 2nd candle not complete yet
            if mixed and c[j]["t"] >= t2:
                if c[j]["c"] > k1["h"]:
                    state = 1
                elif c[j]["c"] < k1["l"]:
                    state = -1
            out[j] = state
    return out


def body_engulfs(prev: dict, cur: dict) -> bool:
    """Current candle's BODY fully covers the previous candle's body."""
    return max(cur["o"], cur["c"]) >= max(prev["o"], prev["c"]) and min(cur["o"], cur["c"]) <= min(prev["o"], prev["c"])


# ── strength-meter indicators ────────────────────────────────────────────────
def macd_hist(vals: list[float], fast: int = 12, slow: int = 26, sig: int = 9) -> list[float | None]:
    f, s = ema(vals, fast), ema(vals, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(f, s)]
    start = next((i for i, v in enumerate(line) if v is not None), None)
    out: list[float | None] = [None] * len(vals)
    if start is None:
        return out
    sg = ema([v for v in line[start:]], sig)
    for k, v in enumerate(sg):
        if v is not None:
            out[start + k] = line[start + k] - v
    return out


def adx(c: list[dict], n: int = 14) -> dict[str, list[float | None]]:
    """Wilder's ADX with +DI / −DI."""
    L = len(c)
    out = {"adx": [None] * L, "pdi": [None] * L, "mdi": [None] * L}
    if L <= 2 * n:
        return out
    tr, pdm, mdm = [0.0], [0.0], [0.0]
    for i in range(1, L):
        h, l, pc = c[i]["h"], c[i]["l"], c[i - 1]["c"]
        up, dn = h - c[i - 1]["h"], c[i - 1]["l"] - l
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    atr_, p_, m_ = sum(tr[1:n + 1]), sum(pdm[1:n + 1]), sum(mdm[1:n + 1])
    dxs = []
    for i in range(n, L):
        if i > n:
            atr_, p_, m_ = atr_ - atr_ / n + tr[i], p_ - p_ / n + pdm[i], m_ - m_ / n + mdm[i]
        pdi, mdi = (100 * p_ / atr_, 100 * m_ / atr_) if atr_ else (0.0, 0.0)
        out["pdi"][i], out["mdi"][i] = pdi, mdi
        dx = 100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0
        dxs.append(dx)
        if len(dxs) == n:
            a = sum(dxs) / n
            out["adx"][i] = a
        elif len(dxs) > n:
            a = (a * (n - 1) + dx) / n
            out["adx"][i] = a
    return out


def cpr(c: list[dict]) -> dict[str, list[float | None]]:
    """Central Pivot Range from the previous day's H/L/C: pivot, BC, TC (TC ≥ BC)."""
    L = len(c)
    out = {"cpr_tc": [None] * L, "cpr_bc": [None] * L, "pivot": [None] * L}
    by_day: dict = {}
    for i, b in enumerate(c):
        by_day.setdefault(ist_date(b["t"]), []).append(i)
    days = sorted(by_day)
    for di in range(1, len(days)):
        prev = by_day[days[di - 1]]
        h, l, cl = max(c[k]["h"] for k in prev), min(c[k]["l"] for k in prev), c[prev[-1]]["c"]
        p = (h + l + cl) / 3
        bc = (h + l) / 2
        tc = 2 * p - bc
        for j in by_day[days[di]]:
            out["pivot"][j], out["cpr_tc"][j], out["cpr_bc"][j] = p, max(tc, bc), min(tc, bc)
    return out


def vwap(c: list[dict]) -> list[float | None]:
    """Intraday VWAP (resets each day) — needs volume, so it is computed on NIFTY futures candles."""
    out: list[float | None] = [None] * len(c)
    day, pv, vv = None, 0.0, 0.0
    for i, b in enumerate(c):
        d = ist_date(b["t"])
        if d != day:
            day, pv, vv = d, 0.0, 0.0
        v = b.get("v") or 0
        pv += (b["h"] + b["l"] + b["c"]) / 3 * v
        vv += v
        out[i] = pv / vv if vv else None
    return out


def vol_ratio(c: list[dict], n: int = 20) -> list[float | None]:
    """This candle's volume ÷ average of the previous n candles."""
    out: list[float | None] = [None] * len(c)
    vols = [b.get("v") or 0 for b in c]
    for i in range(n, len(c)):
        avg = sum(vols[i - n:i]) / n
        out[i] = vols[i] / avg if avg else None
    return out


def pullback(c: list[dict], ema9: list[float | None]) -> list[int | None]:
    """Trend-pullback trigger: +1 when the previous candle dipped to EMA 9 (low ≤ EMA9 + 2) and this candle is green
    and closes above the previous high; −1 for the mirror (previous high ≥ EMA9 − 2, red, close below previous low)."""
    out: list[int | None] = [None] * len(c)
    for i in range(1, len(c)):
        e = ema9[i]
        if e is None:
            continue
        b, p = c[i], c[i - 1]
        if p["l"] <= e + 2 and b["c"] > b["o"] and b["c"] > p["h"]:
            out[i] = 1
        elif p["h"] >= e - 2 and b["c"] < b["o"] and b["c"] < p["l"]:
            out[i] = -1
        else:
            out[i] = 0
    return out


def ext_atr(c: list[dict], ema20: list[float | None], atr14: list[float | None]) -> list[float | None]:
    """How stretched price is from EMA 20, in ATRs (|close − EMA20| ÷ ATR14)."""
    return [abs(b["c"] - e) / a if e is not None and a else None for b, e, a in zip(c, ema20, atr14)]


def day_room(c: list[dict], days: int = 10, min_days: int = 5) -> dict[str, list[float | None]]:
    """How far NIFTY can still go today if it makes its average daily range (user, 2026-12-08: "can it move 50 from here?").
    adr = mean (high − low) of the previous `days` sessions; room_up = today's low so far + adr − close (CALL),
    room_down = close − (today's high so far − adr) (PUT). Negative = today already beyond its usual range."""
    n = len(c)
    out = {k: [None] * n for k in ("adr", "room_up", "room_down")}
    by_day: dict = {}
    for i, b in enumerate(c):
        by_day.setdefault(ist_date(b["t"]), []).append(i)
    ds = sorted(by_day)
    rng = {d: max(c[k]["h"] for k in by_day[d]) - min(c[k]["l"] for k in by_day[d]) for d in ds}
    for di, d in enumerate(ds):
        prev = ds[max(0, di - days):di]
        if len(prev) < min_days:
            continue
        a = sum(rng[x] for x in prev) / len(prev)
        hi, lo = -1e18, 1e18
        for j in by_day[d]:
            hi, lo = max(hi, c[j]["h"]), min(lo, c[j]["l"])
            out["adr"][j] = round(a, 1)
            out["room_up"][j] = round(lo + a - c[j]["c"], 1)
            out["room_down"][j] = round(c[j]["c"] - (hi - a), 1)
    return out
