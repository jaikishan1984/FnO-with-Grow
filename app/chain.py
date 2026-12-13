"""Option-chain rules from the sheet: R4 PCR, R5 OI side, R6 support/resistance, R7 IV strike band,
R8 Greeks strike pick, R9 stop beyond support, R11 expiry day, R20 target points.

Inputs are the parsed Groww option chain ({"spot", "rows": [{"strike", "CE": {...}, "PE": {...}}]}).
"""
from __future__ import annotations

import time
from datetime import datetime

from .indicators import IST
from . import instrument as inst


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
            "atm": atm, "atm_iv": round(sum(ivs) / len(ivs), 2) if ivs else None, "no_oi": bool(chain.get("no_oi"))}


def checks(side: str, s: dict, cfg: dict) -> list[dict]:
    """R4/R5/R6 gate for a CE or PE setup. Each item: {rule, pass, detail}."""
    if s.get("no_oi"):  # MCX (Natural Gas): Groww has no OI data, so the OI rules can't be checked (config/instruments.yaml)
        return [{"rule": "R4–R6 OI", "pass": True, "na": True,
                 "detail": "not available: Groww has no OI/PCR data for this instrument, OI rules skipped"}]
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
    # R6 — CALL near support, PUT near resistance; mid-range = no trade.
    # Breakout (user, 2026-12-08): CALL also allowed once price closes `breakout_points` above resistance
    # (the max Call-OI wall); PUT once price closes `breakout_points` below support (the max Put-OI wall).
    sup, res, spot = s["support"], s["resistance"], s["spot"]
    near = cfg.get("near_points", 60)
    bo = cfg.get("breakout_points", 10)
    room_need = cfg.get("room_points", 0)  # trend setups: need this much free space before the opposite OI wall
    if room_need and side == "CE" and res - spot >= room_need:
        out.append({"rule": "R6 S/R", "pass": True, "detail": f"room to resistance {res}: {res - spot:+.0f} pts (need ≥ {room_need})"})
    elif room_need and side == "PE" and spot - sup >= room_need:
        out.append({"rule": "R6 S/R", "pass": True, "detail": f"room to support {sup}: {spot - sup:+.0f} pts (need ≥ {room_need})"})
    elif side == "CE":
        if abs(spot - sup) <= near:
            out.append({"rule": "R6 S/R", "pass": True, "detail": f"spot {spot:.0f} near support {sup} ({spot - sup:+.0f} pts; ≤ {near})"})
        elif cfg.get("breakout", True) and spot >= res + bo:
            out.append({"rule": "R6 S/R", "pass": True, "breakout": True,
                        "detail": f"BREAKOUT: spot {spot:.0f} above resistance {res} ({spot - res:+.0f} pts; ≥ {bo})"})
        else:
            out.append({"rule": "R6 S/R", "pass": False,
                        "detail": f"spot {spot:.0f}: {spot - sup:+.0f} from support {sup} (need ≤ {near}) and {spot - res:+.0f} from resistance {res} (breakout needs ≥ +{bo})"})
    else:
        if abs(res - spot) <= near:
            out.append({"rule": "R6 S/R", "pass": True, "detail": f"spot {spot:.0f} near resistance {res} ({res - spot:+.0f} pts; ≤ {near})"})
        elif cfg.get("breakout", True) and spot <= sup - bo:
            out.append({"rule": "R6 S/R", "pass": True, "breakout": True,
                        "detail": f"BREAKDOWN: spot {spot:.0f} below support {sup} ({spot - sup:+.0f} pts; ≤ −{bo})"})
        else:
            out.append({"rule": "R6 S/R", "pass": False,
                        "detail": f"spot {spot:.0f}: {res - spot:+.0f} from resistance {res} (need ≤ {near}) and {spot - sup:+.0f} from support {sup} (breakdown needs ≤ −{bo})"})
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


def move_needed(spot: float, k: float, side: str, iv_pct: float, yrs: float, gain: float) -> float | None:
    """NIFTY points needed for this option to gain `gain` premium points (Black-Scholes, same IV and time)."""
    from .groww_data import _bs
    if not iv_pct or spot <= 0:
        return None
    iv, sg = iv_pct / 100, 1 if side == "CE" else -1
    p0 = _bs(spot, k, yrs, iv, side)["price"]
    if _bs(spot + sg * 300, k, yrs, iv, side)["price"] < p0 + gain:
        return None
    lo, hi = 0.0, 300.0
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (lo, m) if _bs(spot + sg * m, k, yrs, iv, side)["price"] >= p0 + gain else (m, hi)
    return round(hi, 1)


def pick_itm_for_move(chain: dict, s: dict, side: str, cfg: dict, gain: float, max_premium: float | None) -> dict | None:
    """Golden rule (user, 2026-12-08): buy IN THE MONEY, never OTM. Choose the nearest ITM strike whose +`gain`
    premium points need at most `max_move_for_target` NIFTY points (50 or 100 or 150 in: whatever does it)."""
    step = cfg.get("strike_step", 50)
    sgn = 1 if side == "CE" else -1
    spot, atm = s["spot"], s["atm"]
    t = chain.get("asof") or time.time()
    exp = chain.get("expiry") or s.get("expiry")
    yrs = 1 / 365
    if exp:
        e = datetime.fromisoformat(str(exp)).replace(hour=inst.CLOSE[0], minute=inst.CLOSE[1], tzinfo=IST).timestamp()
        yrs = max(e - t, 300) / (365 * 86400)
    rows = {r["strike"]: r for r in chain["rows"]}
    with_iv = [(r["strike"], r[side]["iv"]) for r in chain["rows"] if r[side].get("iv")]
    fastest = cfg.get("strike_pick") == "fastest"
    if fastest:
        # user, 2026-12-09: ATM or ITM (never OTM), at most `max_itm_points` deep; take the one that reaches +gain fastest
        deep = int(cfg.get("max_itm_points", 200))
        ks = [atm - sgn * step * i for i in range(deep // step + 2)]
        ks = [k for k in ks if k == atm or 0 < sgn * (spot - k) <= deep]
        # user's experience (2026-12-09): IV < 15 → ITM only; IV 15–20 (or higher) → ATM allowed; expiry day → ITM only
        if cfg.get("expiry_day") or cfg.get("iv_band_now") == "ITM":
            ks = [k for k in ks if sgn * (spot - k) > 0]
    else:
        first_itm = atm if sgn * (spot - atm) > 0 else atm - sgn * step  # ATM itself counts if already in the money
        ks = [first_itm - sgn * step * i for i in range(cfg.get("max_itm_strikes", 4))]
    cands = []
    for k in ks:
        leg = rows.get(k, {}).get(side) or {}
        if not leg.get("ltp") or (max_premium and leg["ltp"] > max_premium):
            continue
        iv = leg.get("iv") or (min(with_iv, key=lambda x: abs(x[0] - k))[1] if with_iv else s.get("atm_iv"))
        need = move_needed(spot, k, side, iv, yrs, gain)
        delta = leg.get("delta")
        if delta is None and iv:
            from .groww_data import _bs
            delta = _bs(spot, k, yrs, iv / 100, side)["delta"]
        cands.append({"strike": k, **leg, "delta": delta, "move_needed": need, "itm_by": round(sgn * (spot - k))})
    if not cands:
        return None
    lim = cfg.get("max_move_for_target", 28)
    ok = [c for c in cands if c["move_needed"] is not None and c["move_needed"] <= lim]
    if fastest:
        best = min(cands, key=lambda c: c["move_needed"] or 1e9)
        # Greeks tie-break (user, R8): among strikes about as fast (within 1 NIFTY pt), prefer highest |delta|,
        # lowest |theta|, lowest OI. Never pick a strike because it is cheap.
        close = [c for c in cands if c["move_needed"] is not None and best["move_needed"] is not None
                 and c["move_needed"] <= best["move_needed"] + 1.0]
        if len(close) > 1:
            def rk(key, rev):
                order = sorted(close, key=lambda c: abs(c.get(key) or 0), reverse=rev)
                return {c["strike"]: i for i, c in enumerate(order)}
            rd, rt, ro = rk("delta", True), rk("theta", False), rk("oi", False)
            best = min(close, key=lambda c: (rd[c["strike"]] + rt[c["strike"]] + ro[c["strike"]], c["move_needed"]))
    else:
        best = ok[0] if ok else min(cands, key=lambda c: c["move_needed"] or 1e9)
    best = dict(best, abs_delta=abs(best["delta"] or 0.5), abs_theta=abs(best.get("theta") or 0))
    best["candidates"] = [{"strike": c["strike"], "ltp": c["ltp"], "delta": c["delta"], "theta": c.get("theta"),
                           "oi": c.get("oi"), "move_needed": c["move_needed"], "itm_by": c["itm_by"]} for c in cands]
    return best


def pick_by_delta(chain: dict, s: dict, side: str, cfg: dict, max_premium: float | None) -> dict | None:
    """Rule set S05 (user, 2026-12-13): the strike whose |delta| is closest to `delta_target` (0.55), inside
    `delta_min`–`delta_max`, premium ≤ the guardrail cap. Groww's delta when it sends one, else Black-Scholes."""
    from .groww_data import _bs
    lo, hi, want = float(cfg.get("delta_min", 0.35)), float(cfg.get("delta_max", 0.70)), float(cfg.get("delta_target", 0.55))
    spot, t = s["spot"], chain.get("asof") or time.time()
    exp = chain.get("expiry") or s.get("expiry")
    yrs = 1 / 365
    if exp:
        e = datetime.fromisoformat(str(exp)).replace(hour=inst.CLOSE[0], minute=inst.CLOSE[1], tzinfo=IST).timestamp()
        yrs = max(e - t, 300) / (365 * 86400)
    sgn = 1 if side == "CE" else -1
    cands = []
    for r in chain["rows"]:
        leg = r[side]
        if not leg.get("ltp") or (max_premium and leg["ltp"] > max_premium):
            continue
        d = leg.get("delta")
        iv = leg.get("iv") or s.get("atm_iv")
        if d is None and iv:
            d = _bs(spot, r["strike"], yrs, iv / 100, side)["delta"]
        if d is None or not lo <= abs(d) <= hi:
            continue
        cands.append({"strike": r["strike"], **leg, "delta": d, "itm_by": round(sgn * (spot - r["strike"])),
                      "move_needed": None})
    if not cands:
        return None
    best = min(cands, key=lambda c: (abs(abs(c["delta"]) - want), -abs(c["delta"])))
    best = dict(best, abs_delta=abs(best["delta"]), abs_theta=abs(best.get("theta") or 0))
    best["candidates"] = [{"strike": c["strike"], "ltp": c["ltp"], "delta": c["delta"], "theta": c.get("theta"),
                           "oi": c.get("oi"), "itm_by": c["itm_by"]} for c in sorted(cands, key=lambda c: c["strike"])]
    return best


def pick_strike(chain: dict, s: dict, side: str, band: str, cfg: dict, max_premium: float | None) -> dict | None:
    """R8: inside the IV band pick highest |delta|, lowest |theta|, lowest OI (rank sum). Never pick on cheapness.
    strike_pick: move → pick_itm_for_move (ITM only, chosen by the NIFTY move needed for the premium target)."""
    if cfg.get("strike_pick") in ("move", "fastest"):
        return pick_itm_for_move(chain, s, side, cfg, cfg.get("premium_target_points", 20), max_premium)
    if cfg.get("strike_pick") == "delta":
        return pick_by_delta(chain, s, side, cfg, max_premium)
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
    if ex.get("mode") == "fixed":
        # tested setups: exit on NIFTY reaching ±index_target_points / ∓index_sl_points (premium shown via delta)
        sgn = 1 if side == "CE" else -1
        tp_i, sl_i = ex.get("index_target_points", 20), ex.get("index_sl_points", 25)
        entry = opt["ltp"]
        tgt_pts, sl_pts = round(delta * tp_i, 1), round(delta * sl_i, 1)
        on_prem = ex.get("target_on", "index") == "premium"
        if on_prem:  # target = +N option points; index_target is only the estimated NIFTY move for it
            tgt_pts = float(ex.get("premium_target_points", 20))
            tp_i = opt.get("move_needed") or round(tgt_pts / delta)
        sl_prem = ex.get("sl_on") == "premium"
        if sl_prem:  # user, 2026-12-09: stop in OPTION points too (1:1); index_sl is only the estimated NIFTY move
            sl_pts = float(ex.get("premium_sl_points", 20))
            sl_i = opt.get("move_needed") or round(sl_pts / delta)
        return {"entry_premium": entry, "target_pts": tgt_pts, "sl_pts": sl_pts,
                "target_premium": round(entry + tgt_pts, 2), "sl_premium": round(max(entry - sl_pts, 0.05), 2),
                "index_sl": round(spot - sgn * sl_i, 2), "index_target": round(spot + sgn * tp_i, 2),
                "target_capped_by_wall": False, "wall": None, "move_needed": opt.get("move_needed"), "itm_by": opt.get("itm_by"),
                "exit_by": ("premium target, premium stop" if on_prem and sl_prem else "premium target, NIFTY stop" if on_prem
                            else "index"), "target_on": "premium" if on_prem else "index",
                "sl_on": "premium" if sl_prem else "index",
                "target_pct": round(100 * tgt_pts / entry, 1) if entry else None,
                "sl_pct": round(100 * sl_pts / entry, 1) if entry else None}
    if side == "CE" and spot > s["resistance"]:
        # breakout: the broken resistance is the new support → stop 10 pts below it; no OI wall above to cap the target
        index_sl, wall, index_room = s["resistance"] - buf, None, float("inf")
    elif side == "PE" and spot < s["support"]:
        index_sl, wall, index_room = s["support"] + buf, None, float("inf")
    elif side == "CE":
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
