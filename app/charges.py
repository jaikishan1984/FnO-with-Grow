"""Per-trade charges for an option buy (buy + sell), split the way a contract note shows them.
Rates live in config/charges.yaml (estimates: check against a Groww contract note)."""
from __future__ import annotations

from pathlib import Path

import yaml

CFG = Path(__file__).resolve().parent.parent / "config" / "charges.yaml"
_cache: dict = {}


def rates() -> dict:
    m = CFG.stat().st_mtime if CFG.exists() else 0
    if _cache.get("m") != m:
        _cache.update(m=m, r=yaml.safe_load(CFG.read_text()) if CFG.exists() else {})
    return _cache["r"]


def breakdown(buy_value: float, sell_value: float, orders: int = 2) -> dict:
    r = rates()
    turnover = buy_value + sell_value
    brk = r.get("brokerage_per_order_inr", 20) * orders
    stt = r.get("stt_sell_pct", 0.1) / 100 * sell_value
    exch = r.get("exchange_txn_pct", 0.03503) / 100 * turnover
    sebi = r.get("sebi_fee_pct", 0.0001) / 100 * turnover
    ipft = r.get("ipft_pct", 0.0005) / 100 * turnover
    stamp = r.get("stamp_duty_buy_pct", 0.003) / 100 * buy_value
    gst = r.get("gst_pct", 18) / 100 * (brk + exch + sebi + ipft)
    out = {"brokerage": brk, "stt": stt, "exchange": exch, "sebi": sebi, "ipft": ipft, "stamp": stamp, "gst": gst}
    out = {k: round(v, 2) for k, v in out.items()}
    out["total"] = round(sum(out.values()), 2)
    return out


def for_position(p: dict) -> dict:
    """Charges for a trade; an open trade is priced as if sold at the current price."""
    sell = p.get("exit_premium") if p.get("status") == "closed" and p.get("exit_premium") is not None else p.get("ltp")
    return breakdown(p["entry_premium"] * p["qty"], (sell or p["entry_premium"]) * p["qty"])
