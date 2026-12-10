"""Day archive (user, 2026-12-10): every morning the desk starts blank; the finished day is kept in
data/archive/<date>.json (its whole trade journal: trades with reviews, hour verdicts, day verdict, NIFTY candles)
and shown on the History page, grouped month → week (Mon–Fri) → day. Anything older than KEEP_DAYS is deleted
automatically (archive, reports, pulse samples, replay files, glitch logs, journal lines)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from .indicators import IST

DATA = Path(__file__).resolve().parent.parent / "data"
DIR = DATA / "archive"
KEEP_DAYS = 31
PRUNE_DIRS = ("archive", "reports", "pulse", "catchup", "glitches")  # files named <YYYY-MM-DD>…


def path(day: str) -> Path:
    return DIR / f"{day}.json"


def has(day: str) -> bool:
    return path(day).exists()


def save(day: str, payload: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = path(day).with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, default=str))
    tmp.replace(path(day))


def load(day: str) -> dict | None:
    try:
        return json.loads(path(day).read_text())
    except (OSError, ValueError):
        return None


def _day_of(name: str) -> date | None:
    try:
        return date.fromisoformat(name[:10])
    except ValueError:
        return None


def prune(today: date, keep_days: int = KEEP_DAYS) -> list[str]:
    """Delete everything dated more than keep_days before today. Returns what was removed."""
    cut = today - timedelta(days=keep_days)
    gone = []
    for sub in PRUNE_DIRS:
        d = DATA / sub
        if not d.is_dir():
            continue
        for f in d.iterdir():
            fd = _day_of(f.name)
            if fd and fd < cut and f.is_file():
                f.unlink()
                gone.append(f"{sub}/{f.name}")
    j = DATA / "journal.jsonl"
    if j.exists():
        lines = j.read_text().splitlines()
        keep = []
        for ln in lines:
            try:
                ts = json.loads(ln).get("ts", 0)
            except ValueError:
                continue
            if datetime.fromtimestamp(ts, IST).date() >= cut:
                keep.append(ln)
        if len(keep) != len(lines):
            tmp = j.with_suffix(".tmp")
            tmp.write_text("\n".join(keep) + ("\n" if keep else ""))
            tmp.replace(j)
            gone.append(f"journal.jsonl: {len(lines) - len(keep)} old lines")
    return gone


def _brief(day: str, a: dict) -> dict:
    """One line per day for the History list."""
    tot = a.get("totals") or {}
    tk, wt, ms = tot.get("taken") or {}, tot.get("watched") or {}, tot.get("missed") or {}
    dv = a.get("day_verdict") or {}
    d = date.fromisoformat(day)
    return {"date": day, "label": d.strftime("%a %-d %b"), "weekday": d.strftime("%a"),
            "verdict": dv.get("verdict"), "kind": dv.get("kind"),
            "counted": tk.get("trades", 0), "wins": tk.get("wins", 0), "losses": tk.get("losses", 0),
            "net": tk.get("net", 0), "net_after": tk.get("net_after", 0),
            "watched": wt.get("trades", 0), "missed": ms.get("trades", 0),
            "first_hour": (a.get("first_hour") or {}).get("verdict")}


def _sum(days: list[dict]) -> dict:
    return {k: sum(x[k] for x in days) for k in ("counted", "wins", "losses", "net", "net_after", "watched", "missed")} | {
        "days": len(days)}


def history(today: date) -> dict:
    """Months (newest first) → weeks Mon–Fri (Week 1, 2… of that month, newest first) → days."""
    days = []
    if DIR.is_dir():
        for f in sorted(DIR.glob("*.json"), reverse=True):
            d = _day_of(f.name)
            if not d or d >= today:
                continue
            a = load(str(d))
            if a:
                days.append(_brief(str(d), a))
    months: dict[str, dict] = {}
    for x in days:
        d = date.fromisoformat(x["date"])
        m = months.setdefault(d.strftime("%Y-%m"), {"key": d.strftime("%Y-%m"), "label": d.strftime("%B %Y"), "weeks": {}})
        mon = d - timedelta(days=d.weekday())
        w = m["weeks"].setdefault(str(mon), {"monday": str(mon), "days": []})
        w["days"].append(x)
    out = []
    for m in months.values():
        weeks = sorted(m["weeks"].values(), key=lambda w: w["monday"])
        for w in weeks:
            mon = date.fromisoformat(w["monday"])
            fri = mon + timedelta(days=4)
            first = min(date.fromisoformat(x["date"]) for x in w["days"])  # calendar week of the month: 1st–…
            i = (first.day + first.replace(day=1).weekday() - 1) // 7 + 1
            w["n"] = i
            w["label"] = f"Week {i}"
            w["range"] = (f"{mon.day}–{fri.day} {fri.strftime('%b')}" if mon.month == fri.month
                          else f"{mon.day} {mon.strftime('%b')} – {fri.day} {fri.strftime('%b')}")
            w["total"] = _sum(w["days"])
        m["weeks"] = list(reversed(weeks))
        m["total"] = _sum([x for w in weeks for x in w["days"]])
        out.append(m)
    return {"months": out, "keep_days": KEEP_DAYS, "count": len(days)}
