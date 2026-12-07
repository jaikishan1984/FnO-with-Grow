"""Option-chain rules from the sheet: R4 PCR, R5 OI side, R6 support/resistance, R7 IV strike band,
R8 Greeks strike pick, R9 stop beyond support, R11 expiry day, R20 target points.

Inputs are the parsed Groww option chain ({"spot", "rows": [{"strike", "CE": {...}, "PE": {...}}]}).
"""
from __future__ import annotations


def summary(chain: dict) -> dict:
    rows = chain["rows"]
    spot = chain["spot"]
    # Groww's OI analysis gives PCR and totals over the whole chain; fall back to summing rows.
    ce_oi = chain.get("total_call_oi") or sum(r["CE"]["oi"] or 0 for r in rows)
    pe_oi = chain.get("total_put_oi") or sum(r["PE"]["oi"] or 0 for r in rows)
    pcr = chain.get("pcr") or (pe_oi / ce_oi if ce_oi else None)
    support = max(rows, key=lambda r: r["PE"]["oi"] or 0)["strike"]       # R6 highest Put OI
    resistance = max(rows, key=lambda r: r["CE"]["oi"] or 0)["strike"]    # R6 highest Call OI
    atm = chain.get("atm") or min(rows, key=lambda r: abs(r["strike"] - spot))["strike"]
    atm_row = next((r for r in rows if r["strike"] == atm), min(rows, key=lambda r: abs(r["strike"] - spot)))
    ivs = [x for x in (atm_row["CE"].get("iv"), atm_row["PE"].get("iv")) if x]
    return {"spot": spot, "pcr": round(pcr, 3) if pcr else None, "expiry": chain.get("expiry"),
            "call_oi": ce_oi, "put_oi": pe_oi, "support": support, "resistance": resistance,
            "atm": atm, "atm_iv": round(sum(ivs) / len(ivs), 2) if ivs else None}


def checks(side: str, s: dict, cfg: dict) -> list[dict]:
    """R4/R5/R6 gate for a CE or PE setup. Each item: {rule, pass, detail}."""
    out = []
    p = cfg.get("pcr", {})
    pcr = s["pcr"]
    lo_nt, hi_nt = p.get("no_trade_between", [1.00, 1.10])
    lo_sc, hi_sc = p.get("scalp_between", [1.10, 1.20])
    if pcr is None:
        out.append({"rule": "R4 PCR", "pass": False, "detail": "PCR unavailable"})
    elif lo_nt <= pcr < hi_nt:
        out.append({"rule": "R4 PCR", "pass": False, "detail": f"PCR {pcr} in {lo_nt}–{hi_nt}: sideways, no trade"})
    elif side == "CE" and pcr < p.get("put_below", 0.80):
        out.append({"rule": "R4 PCR", "pass": False, "detail": f"PCR {pcr} < {p.get('put_below', 0.80)}: PUT side only"})
    elif side == "PE" and pcr > p.get("call_above", 1.20):
        out.append({"rule": "R4 PCR", "pass": False, "detail": f"PCR {pcr} > {p.get('call_above', 1.20)}: CALL side only"})
    else:
        scalp = lo_sc <= pcr < hi_sc
        out.append({"rule": "R4 PCR", "pass": True, "scalp": scalp,
                    "detail": f"PCR {pcr}" + (" (1.10–1.20: SCALP ONLY)" if scalp else "")})
    # R5 — buy the side with LOWER total OI; roughly equal = no trade
    band = cfg.get("oi_equal_band_pct", 5) / 100
    c, q = s["call_oi"], s["put_oi"]
    if abs(c - q) / max(c, q) < band:
        out.append({"rule": "R5 OI", "pass": False, "detail": f"Call OI ≈ Put OI (within {band:.0%}): no trade"})
    else:
        lower = "CE" if c < q else "PE"
        out.append({"rule": "R5 OI", "pass": lower == side,
                    "detail": f"Call OI {c/1e5:.1f}L vs Put OI {q/1e5:.1f}L: lower = {lower}"})
    # R6 — CALL near support, PUT near resistance; mid-range = no trade
    sup, res, spot = s["support"], s["resistance"], s["spot"]
    near = cfg.get("near_points", 60)
    if side == "CE":
        ok = abs(spot - sup) <= near
        out.append({"rule": "R6 S/R", "pass": ok, "detail": f"spot {spot:.0f} vs support {sup} ({spot - sup:+.0f} pts; near ≤ {near})"})
    else:
        ok = abs(res - spot) <= near
        out.append({"rule": "R6 S/R", "pass": ok, "detail": f"spot {spot:.0f} vs resistance {res} ({res - spot:+.0f} pts; near ≤ {near})"})
    return out


def iv_band(atm_iv: float | None, cfg: dict, expiry_day: bool) -> str:
    """R7: IV < 15 ITM, 15–20 ATM, > 20 OTM. R11: never OTM on expiry day."""
    b = cfg.get("iv_band", {})
    if atm_iv is None:
        band = "ATM"
    elif atm_iv < b.get("itm_below", 15):
        band = "ITM"
    elif atm_iv > b.get("otm_above", 20):
        band = "OTM"
    else:
        band = "ATM"
    if expiry_day and band == "OTM":
        band = "ATM"
    return band


def pick_strike(chain: dict, s: dict, side: str, band: str, cfg: dict, max_premium: float | None) -> dict | None:
    """R8: inside the IV band pick highest |delta|, lowest |theta|, lowest OI (rank sum). Never pick on cheapness."""
    step = cfg.get("strike_step", 50)
    n = cfg.get("band_strikes", 2)
    atm = s["atm"]
    sgn = 1 if side == "CE" else -1  # ITM for CE is below spot
    if band == "ITM":
        targets = [atm - sgn * step * i for i in range(1, n + 1)]
    elif band == "OTM":
        targets = [atm + sgn * step * i for i in range(1, n + 1)]
    else:
        targets = [atm] + [atm - sgn * step, atm + sgn * step][: max(0, n - 1)]
    cands = []
    for r in chain["rows"]:
        if r["strike"] in targets and r[side]["ltp"] and r[side]["delta"] is not None:
            if max_premium and r[side]["ltp"] > max_premium:
                continue
            cands.append({"strike": r["strike"], **r[side]})
    if not cands:
        return None
    def rank(key, reverse):
        order = sorted(cands, key=lambda c: c[key], reverse=reverse)
        return {c["strike"]: i for i, c in enumerate(order)}
    for c in cands:
        c["abs_delta"], c["abs_theta"] = abs(c["delta"]), abs(c["theta"] or 0)
    rd, rt, ro = rank("abs_delta", True), rank("abs_theta", False), rank("oi", False)
    for c in cands:
        c["score"] = rd[c["strike"]] + rt[c["strike"]] + ro[c["strike"]]
    best = min(cands, key=lambda c: (c["score"], -c["abs_delta"]))
    best["candidates"] = [{"strike": c["strike"], "ltp": c["ltp"], "delta": c["delta"], "theta": c["theta"],
                           "oi": c["oi"], "score": c["score"]} for c in sorted(cands, key=lambda c: c["strike"])]
    return best


def trade_levels(side: str, spot: float, s: dict, opt: dict, ex: dict, swing_low: float, swing_high: float) -> dict:
    """R9 stop 10 pts beyond support (CALL) / resistance (PUT); R20 book ~20–25 premium points, capped at the
    opposite OI wall (R10 target at resistance). Premium points are estimated with the strike's delta."""
    delta = abs(opt["delta"]) or 0.5
    buf = ex.get("sl_buffer_points", 10)
    if side == "CE":
        base = min(s["support"], swing_low) if s["support"] <= spot else swing_low
        index_sl = base - buf
        wall = s["resistance"]
        index_room = wall - spot
    else:
        base = max(s["resistance"], swing_high) if s["resistance"] >= spot else swing_high
        index_sl = base + buf
        wall = s["support"]
        index_room = spot - wall
    sl_dist = min(max(abs(spot - index_sl), ex.get("min_sl_points", 15)), ex.get("max_sl_points", 60))
    sgn = 1 if side == "CE" else -1
    index_sl = spot - sgn * sl_dist
    sl_pts = round(delta * sl_dist, 1)
    want = ex.get("premium_target_points", 20)
    room_pts = delta * max(index_room, 0)
    tgt_pts = round(min(want, room_pts) if room_pts > 0 else want, 1)
    capped = room_pts < want
    index_tgt = spot + sgn * (tgt_pts / delta)
    entry = opt["ltp"]
    return {"entry_premium": entry, "target_pts": tgt_pts, "sl_pts": sl_pts,
            "target_premium": round(entry + tgt_pts, 2), "sl_premium": round(max(entry - sl_pts, 0.05), 2),
            "index_sl": round(index_sl, 2), "index_target": round(index_tgt, 2),
            "target_capped_by_wall": capped, "wall": wall,
            "target_pct": round(100 * tgt_pts / entry, 1) if entry else None,
            "sl_pct": round(100 * sl_pts / entry, 1) if entry else None}
