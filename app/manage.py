"""In-trade management (user, 2026-12-10): rules that only start AFTER a paper trade is entered.

Every tick, for each open paper trade (counted and watched):
  1. Target +30: when ALL three premium-pulse windows (1, 5, 15 min) are on the trade's side AND the current hour's
     trend is on the trade's side (PUT: all red + hour TRENDY RED), the target moves from +20 to +30 option pts.
     The stop stays at -20. Once raised it stays raised.
  2. Early exit: after 15 minutes in the trade, if the 5- and 15-min pulse are NOT on the trade's side, the current
     hour's trend is not with the trade, and the premium never got more than +10 above entry, the trade is cut at
     the current price ("not working").
The pulse could not be backtested (Groww keeps no premium history), so these rules are tested live on paper.
Settings: `manage:` in config/rules.yaml.
"""
from __future__ import annotations

from datetime import datetime

from .indicators import IST

WANT = {"CE": ("ce", "green"), "PE": ("pe", "red")}


def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def apply(desk, t: float, sides: dict[int, str | None], trend: str | None, cfg: dict, spot: float | None) -> list[str]:
    """sides = pulse reading per window {1: 'ce'|'pe'|'stuck'|'mixed'|None, 5: …, 15: …};
    trend = current hour 'green' / 'red' / 'neutral' / 'choppy' / None. Returns what changed (for the log)."""
    if not cfg.get("enabled", True):
        return []
    up_to = float(cfg.get("extend_target_points", 30))
    after = float(cfg.get("early_exit_after_min", 15)) * 60
    max_gain = float(cfg.get("early_exit_max_gain", 10))
    done = []
    for p in desk.positions:
        if p.get("status") != "open" or p.get("kind") != "paper":
            continue
        want_side, want_trend = WANT[p["side"]]
        ltp = p.get("ltp") or p["entry_premium"]
        gain = ltp - p["entry_premium"]
        p["peak_pts"] = round(max(p.get("peak_pts", gain), gain), 2)
        if p["peak_pts"] > max_gain and not p.get("reached_gain"):
            p["reached_gain"] = True
            desk._j("paper_update", id=p["id"], reached_gain=True)
        pulse_all = all(sides.get(m) == want_side for m in (1, 5, 15))
        trend_with = trend == want_trend
        p["manage_now"] = {"pulse": {str(m): sides.get(m) for m in (1, 5, 15)}, "trend": trend,
                           "pulse_all_with": pulse_all, "trend_with": trend_with}
        # 1. ride a winner: target +20 → +30 (stop unchanged)
        if not p.get("extended") and p.get("target_on") == "premium" and pulse_all and trend_with:
            new_t = round(p["entry_premium"] + up_to, 2)
            if new_t > p["target_premium"]:
                note = (f"{_hm(t)} target raised to +{up_to:.0f}: pulse 1/5/15 min all "
                        f"{'CALL' if want_side == 'ce' else 'PUT'} side and the hour is trending "
                        f"{'up' if want_trend == 'green' else 'down'}")
                p.update(target_premium=new_t, target_pts=up_to, extended=True, extended_at=t, manage_note=note)
                desk._j("paper_update", id=p["id"], target_premium=new_t, target_pts=up_to, extended=True,
                        extended_at=t, manage_note=note)
                done.append(f"{p['contract']}: {note}")
        # 2. cut a trade that isn't working
        if (t - p["opened"] >= after and not p.get("reached_gain") and p["peak_pts"] <= max_gain
                and sides.get(5) is not None and sides.get(15) is not None
                and sides.get(5) != want_side and sides.get(15) != want_side and not trend_with):
            why = (f"early exit {gain:+.1f} option pts: {int((t - p['opened']) // 60)} min in, never above "
                   f"+{max_gain:.0f}, pulse 5/15 min not with the trade, hour trend not with the trade")
            p.update(status="closed", closed=t, exit_premium=ltp, exit_reason=why,
                     exit_spot=spot or p.get("spot_now"), manage_note=why)
            desk._j("paper_close", **p)
            done.append(f"{p['contract']}: {why}")
    return done
