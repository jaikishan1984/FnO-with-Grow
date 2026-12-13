"""Settings pop-up on the dashboard (user, 2026-12-13): lot size, target and stop, saved straight into
config/rules.yaml (`sizing:`, `exits.sl`, `exits.target`, `exits.trend_day`) so the file and the page always agree.
Only those lines change; every comment in the file stays. The desk re-reads rules.yaml every tick, so a saved
change applies to the NEXT trade without a restart (an open trade keeps the stop/target it was given).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from . import exits

def read(path: Path) -> dict:
    r = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    ex = r.get("exits") or {}
    sz = r.get("sizing") or {}
    sl = ex.get("sl") if isinstance(ex.get("sl"), dict) else {"value": ex.get("premium_sl_points", 25)}
    tg = ex.get("target") if isinstance(ex.get("target"), dict) else {}
    tr = exits.trail_cfg(ex)
    return {"sizing": {"mode": sz.get("mode", "fixed"), "lots": sz.get("lots", 1)},
            "sl": {"value": sl.get("value", 25)},
            "target": {"normal": tg.get("normal", 25), "trend_max": tg.get("trend_max", 60)},
            "trend_day": {"min_efficiency": float((ex.get("trend_day") or {}).get("min_efficiency", 0.35))},
            "trailing": {"enabled": tr["enabled"], "points": tr["points"]}}


def _num(v, name: str, lo: float, hi: float, whole: bool = False) -> float | int:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: enter a number") from None
    if not lo <= x <= hi:
        raise ValueError(f"{name}: must be between {lo:,.10g} and {hi:,.10g}")
    if whole:
        if x != int(x):
            raise ValueError(f"{name}: must be a whole number")
        return int(x)
    return int(x) if x == int(x) else round(x, 2)


def clean(body: dict) -> dict:
    """The page's form → checked values (raises ValueError with a plain message)."""
    sz, sl, tg, tr = (body.get(k) or {} for k in ("sizing", "sl", "target", "trailing"))
    if sz.get("mode") not in ("fixed", "capital"):
        raise ValueError("Lot size: choose Fixed or Capital")
    return {"sizing": {"mode": sz["mode"], "lots": _num(sz.get("lots", 1), "Lots per trade", 1, 50, True)},
            "sl": {"value": _num(sl.get("value"), "Stop loss", 1, 1000)},
            "target": {"normal": _num(tg.get("normal"), "Fixed target", 1, 1000)},
            "trailing": {"enabled": bool(tr.get("enabled")), "points": _num(tr.get("points", 10), "Trail by", 1, 500)}}


def _fmt(v) -> str:
    return str(v) if not isinstance(v, str) else v


def _ind(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def _skip(s: str) -> bool:
    return not s.strip() or s.lstrip().startswith("#")


def _set_block(lines: list[str], path: list[str], values: dict) -> list[str]:
    """Set `key: value` lines inside the YAML block at `path` (e.g. ["exits", "target"]), keeping every comment.
    A missing key is added at the end of its block; a missing block is added at the end of its parent."""
    start, end, ind = 0, len(lines), -2
    for name in path:
        want = ind + 2
        rx = re.compile(rf"^ {{{want}}}{re.escape(name)}:\s*(#.*)?$")
        k = next((i for i in range(start, end) if rx.match(lines[i])), None)
        if k is None:
            lines.insert(end, f"{' ' * want}{name}:")
            k = end
        ind, start = want, k + 1
        e = start
        while e < len(lines) and (_skip(lines[e]) or _ind(lines[e]) > ind):
            e += 1
        while e > start and _skip(lines[e - 1]) and (not lines[e - 1].strip() or _ind(lines[e - 1]) <= ind):
            e -= 1
        end = e
    child = ind + 2
    for key, val in values.items():
        rx = re.compile(rf"^( {{{child}}}){re.escape(key)}:(\s*)([^#\n]*?)(\s*#.*)?$")
        hit = next((i for i in range(start, end) if rx.match(lines[i])), None)
        if hit is None:
            lines.insert(end, f"{' ' * child}{key}: {_fmt(val)}")
            end += 1
            continue
        m = rx.match(lines[hit])
        old, comment, new = m.group(3), m.group(4) or "", _fmt(val)
        ws = len(comment) - len(comment.lstrip())
        lines[hit] = (f"{m.group(1)}{key}:{m.group(2) or ' '}{new}"
                      + ((" " * max(1, len(old) - len(new) + ws) + comment.lstrip()) if comment else ""))
    return lines


def save(path: Path, body: dict) -> dict:
    v = clean(body)
    lines = path.read_text(encoding="utf-8").split("\n")
    lines = _set_block(lines, ["sizing"], v["sizing"])
    lines = _set_block(lines, ["exits"], {"sl": "{unit: points, value: %s}" % v["sl"]["value"]})
    lines = _set_block(lines, ["exits", "target"], {"unit": "points", "normal": v["target"]["normal"]})
    lines = _set_block(lines, ["exits", "trailing"], {"enabled": "true" if v["trailing"]["enabled"] else "false",
                                                      "points": v["trailing"]["points"]})
    new = "\n".join(lines)
    from .rules import validate
    errs = validate(yaml.safe_load(new))
    if errs:
        raise ValueError("; ".join(errs))
    got = read_text(new)
    for k in ("sizing", "sl", "trailing"):
        if {a: got[k][a] for a in v[k]} != v[k]:
            raise ValueError(f"could not write {k} into rules.yaml (unexpected layout): nothing saved")
    if got["target"]["normal"] != v["target"]["normal"]:
        raise ValueError("could not write the target into rules.yaml (unexpected layout): nothing saved")
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(path)
    return read(path)


def read_text(text: str) -> dict:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "r.yaml"
        p.write_text(text, encoding="utf-8")
        return read(p)


def today(bars_5m: list[dict], spot: float | None, cfg: dict, open_trade: dict | None) -> dict:
    """What target a NEW trade would get right now, for CALL and PUT, from the day so far (live spot as last price)."""
    td, fixed, tr = cfg["trend_day"], cfg["target"]["normal"], cfg["trailing"]
    out = {"ready": bool(bars_5m), "sl": f"−{cfg['sl']['value']} option pts"}
    if bars_5m:
        from .indicators import ist_date
        day = ist_date(bars_5m[-1]["t"])
        today_bars = [dict(b) for b in bars_5m if ist_date(b["t"]) == day]
        if spot and today_bars:
            b = today_bars[-1]
            b.update(c=spot, h=max(b["h"], spot), l=min(b["l"], spot))
        sides = {}
        for side in ("CE", "PE"):
            t_ = exits.day_trend(today_bars, side, td)
            if t_["trend"]:
                pick = (f"first level on the {side} chart (+{fixed} to +{cfg['target']['trend_max']} pts, none → +{fixed})"
                        + (f", trailing stop {tr['points']} pts" if tr["enabled"] else ""))
                sides[side] = {"kind": "trend", "pick": pick}
            else:
                sides[side] = {"kind": "normal", "pick": f"fixed +{fixed} pts"}
        t_ = exits.day_trend(today_bars, "CE", td)
        eff, net = t_.get("eff", 0), t_.get("net", 0)
        word = ("TRENDY UP" if net > 0 else "TRENDY DOWN") if eff >= td["min_efficiency"] else \
               "NEUTRAL" if eff >= 0.2 else "CHOPPY"
        out.update(day=word, eff=eff, net=net, range=t_.get("range"), sides=sides, day_date=str(day))
    if open_trade:
        out["open"] = {"contract": open_trade.get("contract"), "target": open_trade.get("target_premium"),
                       "stop": open_trade.get("sl_premium"), "why": open_trade.get("target_why")}
    return out
