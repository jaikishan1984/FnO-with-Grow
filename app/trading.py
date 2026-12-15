"""Signals → option-chain rules → strike → guardrails → (paper | live) orders, plus the journal.

Time always comes from the data provider's clock (real for Groww live, accelerated for dry run).
No order is ever placed without the user clicking Approve.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from . import chain as ch
from . import exits
from . import instrument as inst
from .indicators import IST, ist_date
from .rules import exit_check
from .paths import DATA, SECRETS

JOURNAL = DATA / "journal.jsonl"


def journal(event: str, **kw) -> None:
    JOURNAL.parent.mkdir(exist_ok=True)
    with JOURNAL.open("a") as f:
        f.write(json.dumps({"ts": time.time(), "event": event, **kw}, default=str) + "\n")


def next_expiry(weekday: int, now: float) -> date:
    n = datetime.fromtimestamp(now, IST)
    days = (weekday - n.weekday()) % 7
    if days == 0 and (n.hour, n.minute) >= inst.CLOSE:
        days = 7
    return n.date() + timedelta(days=days)


def advisory(g: dict) -> bool:
    """Guardrails are advisory (warn, don't block) only for paper / signal modes. Real-money modes stay strict."""
    return g.get("enforcement") == "advisory" and g.get("mode") in ("paper", "signal_only")


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


class Desk:
    def __init__(self, journal_on: bool = True):
        self.soft: list[str] = []
        self.signals: list[dict] = []
        self.positions: list[dict] = []
        self.seen: set[tuple] = set()
        self.journal_on = journal_on

    def _j(self, event, **kw):
        if self.journal_on:
            journal(event, **kw)

    def restore_today(self, now: float, qty: int | None = None) -> "Desk":
        """After a restart, reload today's signals and paper trades from the journal (open trades keep being managed,
        and the day's ₹ profit/loss stop still counts them)."""
        if not JOURNAL.exists():
            return self
        today = datetime.fromtimestamp(now, IST).date()
        sigs, pos = {}, {}
        for line in JOURNAL.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if datetime.fromtimestamp(e.get("ts", 0), IST).date() != today:
                continue
            ev = e.pop("event", None)
            e.pop("ts", None)
            if ev == "signal" and e.get("id"):
                sigs[e["id"]] = e
            elif ev in ("paper_open", "paper_close", "paper_update") and e.get("id"):
                pos[e["id"]] = {**pos.get(e["id"], {}), **e}
        for x in sigs.values():
            if x.get("status") == "pending":
                x["status"] = "approved" if x["id"] in pos else "expired"
            if x.get("setup") and x.get("bar_time"):
                self.seen.add((x["setup"], x["bar_time"]))
        self.signals = sorted(sigs.values(), key=lambda x: -x.get("created", 0))
        self.positions = sorted((p for p in pos.values() if "entry_premium" in p), key=lambda p: -p.get("opened", 0))
        for p in self.positions:
            p.setdefault("auto", p.get("kind") == "paper")  # paper trades are only auto-taken today
            if qty and p.get("kind") == "paper" and p.get("qty") != qty and not (p.get("live") or {}).get("fill"):
                # user, 2026-12-08: show the whole day at the CURRENT lot size (1 lot = 65) so the ₹ day rule reads right
                p["lots"], p["qty"] = max(1, qty // max(1, p["qty"] // max(1, p.get("lots", 1)))), qty
                p["pnl_inr"] = round((p.get("pnl_pts") or 0) * qty, 0)
            p.setdefault("pnl_pts", 0.0); p.setdefault("pnl_inr", 0.0); p.setdefault("ltp", p["entry_premium"])
        return self

    # ── signals ──────────────────────────────────────────────────────────────
    def make_signal(self, hit: dict, chain: dict | None, rules: dict, guard: dict, now: float,
                    bars_5m: list[dict], option_bars=None) -> dict | None:
        """option_bars: symbol -> that contract's 5-min candles today (for the trend-day chart target), or None."""
        key = (hit["setup"], hit["bar_time"])
        if key in self.seen:
            return None
        self.seen.add(key)
        side = hit["side"]
        opt_cfg, ex, ccfg = rules.get("option", {}), rules.get("exits", {}), rules.get("chain", {})
        ex = {**ex, **(hit.get("setup_exits") or {})}      # per-setup exits / strike (user, 2026-12-15: opening scalp)
        ccfg = {**ccfg, **(hit.get("setup_chain") or {})}
        mpd = hit.get("setup_max_per_day")
        if mpd:
            d0 = ist_date(int(now))
            n = sum(1 for x in self.signals if x.get("setup") == hit["setup"] and x.get("status") in ("approved", "observed")
                    and ist_date(int(x["created"])) == d0)
            if n >= mpd:
                return None  # this setup already had its trade(s) today
        expiry = (date.fromisoformat(chain["expiry"]) if chain and chain.get("expiry")
                  else next_expiry(opt_cfg.get("expiry_weekday", 1), now))  # Groww's expiry handles holidays
        expiry_day = expiry == datetime.fromtimestamp(now, IST).date()
        sig = {"id": uuid.uuid4().hex[:8], "created": now, "status": "pending", **hit,
               "expiry": expiry.isoformat(), "expiry_day": expiry_day}
        from .context import trade_context
        sig["quality"] = trade_context(bars_5m, hit["bar_time"], side)  # STRONG / NORMAL / WEAK (display only)
        if not chain or not chain.get("rows"):
            sig.update(status="filtered", filtered_by=["option chain unavailable: R4–R8 cannot be checked"])
            return self._push(sig)
        s = ch.summary(chain)
        sig["chain"] = s
        sig["chain_checks"] = ch.checks(side, s, ccfg)
        failed = [c for c in sig["chain_checks"] if not c["pass"]]
        chain_filter = ccfg.get("filter", True)  # S05 (2026-12-13): false = R4–R6 shown on the signal, never block
        if failed and not chain_filter:
            sig["chain_note"] = "R4–R6 not met (shown only): " + "; ".join(f"{c['rule']}: {c['detail']}" for c in failed)
        elif failed:
            sig.update(status="filtered", filtered_by=[f"{c['rule']}: {c['detail']}" for c in failed])
            return self._push(sig)
        sig["scalp_only"] = chain_filter and any(c.get("scalp") for c in sig["chain_checks"])
        band = ch.iv_band(s["atm_iv"], ccfg, expiry_day)
        lot = (chain or {}).get("lot_size") or guard.get("lot_size", 65)  # Groww's lot size wins
        max_prem = guard.get("max_premium_per_unit_inr")
        opt = ch.pick_strike(chain, s, side, band, {**ccfg, "strike_step": opt_cfg.get("strike_step", 50),
                             "premium_target_points": ex.get("premium_target_points", 20),
                             "iv_band_now": band, "expiry_day": expiry_day}, max_prem)
        if not opt:
            what = ("ATM/ITM" if ccfg.get("strike_pick") == "fastest" else "ITM") if ccfg.get("strike_pick") in ("move", "fastest") else band
            sig.update(status="filtered", filtered_by=[f"R7/R8: no {what} strike within premium limit ₹{max_prem}"])
            return self._push(sig)
        look = bars_5m[-ex.get("swing_lookback", 6):]
        lv = ch.trade_levels(side, s["spot"], s, opt, ex, min(b["l"] for b in look), max(b["h"] for b in look))
        scalp_pts = (ccfg.get("pcr", {}) or {}).get("scalp_points")
        if sig["scalp_only"] and scalp_pts and lv.get("target_on") == "premium":
            # user's experience (2026-12-09): PCR 1.10–1.20 → SCALP: quick ±scalp_points option pts (1:1)
            e = lv["entry_premium"]
            lv.update(target_pts=float(scalp_pts), target_premium=round(e + scalp_pts, 2), scalp=True)
            if lv.get("sl_on") == "premium":
                lv.update(sl_pts=float(scalp_pts), sl_premium=round(max(e - scalp_pts, 0.05), 2))
        if ex.get("sl") or ex.get("target"):
            # S05 (user, 2026-12-13): stop / target in % (or pts) of the entry premium; trend day → first CE/PE chart level
            bars = option_bars(opt["symbol"]) if option_bars else None
            pl = exits.trail_apply(exits.plan(lv["entry_premium"], side, ex, bars_5m, bars, now), lv["entry_premium"], ex)
            pl = exits.step_apply(pl, lv["entry_premium"], ex)  # step stop on trend-day targets (user, 2026-12-15)
            e, d = lv["entry_premium"], abs(opt.get("delta") or 0.5)
            sg = 1 if side == "CE" else -1
            lv.update(target_pts=pl["target_pts"], sl_pts=pl["sl_pts"], target_premium=round(e + pl["target_pts"], 2),
                      sl_premium=round(max(e - pl["sl_pts"], 0.05), 2), target_on="premium", sl_on="premium",
                      index_target=round(s["spot"] + sg * pl["target_pts"] / d, 2),
                      index_sl=round(s["spot"] - sg * pl["sl_pts"] / d, 2),
                      target_kind=pl["target_kind"], target_why=pl["target_why"], day_trend=pl["trend"],
                      target_pct=round(100 * pl["target_pts"] / e, 1) if e else None,
                      sl_pct=round(100 * pl["sl_pts"] / e, 1) if e else None, exit_by="premium target, premium stop",
                      trail=pl.get("trail"), t1_premium=round(e + pl["t1_pts"], 2) if pl.get("t1_pts") else None)
        from .live import account_file   # the chosen broker's last balance check (Groww or Dhan)
        sz = exits.lots_for(opt["ltp"], lot, rules.get("sizing") or {}, guard, account_file())
        lots = sz["lots"]
        sig["lots_why"] = sz["why"]
        if lots == 0:
            sig["capital_note"] = f"capital too small for 1 lot: {sz['why']}"
        qty = lots * lot
        sig.update({
            "band": band, "strike": opt["strike"], "trading_symbol": opt["symbol"],
            "contract": f"{inst.SHORT} {expiry:%d %b} {opt['strike']} {side}",
            "delta": opt["delta"], "theta": opt["theta"], "iv": opt["iv"], "oi": opt["oi"],
            "strike_candidates": opt["candidates"], **lv,
            "lots": lots, "lot_size": lot, "qty": qty,
            "capital_needed": round(opt["ltp"] * qty, 0),
            "reward_inr": round(lv["target_pts"] * qty, 0), "risk_inr": round(lv["sl_pts"] * qty, 0),
            "rr": round(lv["target_pts"] / lv["sl_pts"], 2) if lv["sl_pts"] else None,
        })
        warns = []
        if guard.get("max_daily_loss_inr") and sig["risk_inr"] > guard["max_daily_loss_inr"]:
            warns.append(f"Stop-loss risk ₹{sig['risk_inr']:,.0f} is more than your daily loss limit ₹{guard['max_daily_loss_inr']:,}")
        if sig.get("capital_note"):
            warns.append(sig["capital_note"])
        if sig.get("chain_note"):
            warns.append(sig["chain_note"])
        if any(c.get("breakout") for c in sig["chain_checks"]):
            warns.append("Breakout entry (R6+): price is beyond the OI wall; stop sits 10 pts behind the broken wall")
        if lv.get("target_capped_by_wall"):
            warns.append(f"Target capped: OI wall {lv['wall']} is closer than 20 premium pts")
        if sig["scalp_only"]:
            warns.append(f"PCR 1.10–1.20: SCALP MODE (R4): quick ±{scalp_pts or 20} option pts")
        if expiry_day:
            warns.append("Expiry day: ITM only, dangerous day, no holding (R11)")
        blocks = self.check_guardrails(guard, sig, now, at_creation=True)
        warns += [f"Guardrail (advisory): {w}" for w in self.soft]
        sig["warnings"] = warns
        if lots == 0:
            blocks.append(sig["capital_note"])
        if hit.get("late"):  # never a counted trade; paper auto mode still tracks it as observed
            blocks = blocks + [hit.get("watch_why") or "after the 12:15 entry window"]
        day_only = blocks and all("daily loss limit" in x or "daily profit target" in x or "kill switch" in x
                                  or "entry window" in x or (hit.get("late") and x == hit.get("watch_why"))
                                  or (hit.get("late") and "past square-off" in x) for x in blocks)
        if day_only and guard.get("mode") == "paper" and guard.get("auto_trade") and guard.get("observe_after_stop", True):
            sig["after_day_stop"] = blocks  # stays pending: auto paper tracks it as OBSERVED (not counted)
        elif blocks:
            sig.update(status="blocked", blocked_by=blocks)
        return self._push(sig)

    def _push(self, sig: dict) -> dict:
        self.signals.insert(0, sig)
        del self.signals[200:]
        self._j("signal", **{k: v for k, v in sig.items() if k not in ("conditions", "strike_candidates")})
        return sig

    def expire(self, guard: dict, now: float) -> None:
        ttl = guard.get("signal_valid_seconds", 120)
        for s in self.signals:
            if s["status"] == "pending" and now - s["created"] > ttl:
                s["status"] = "expired"

    # ── guardrails ───────────────────────────────────────────────────────────
    def today_positions(self, now: float, observed: bool = False) -> list[dict]:
        """Today's trades that COUNT. observed=True → only the ones tracked after the day's ₹ stop (not counted)."""
        d = ist_date(int(now))
        return [p for p in self.positions if ist_date(int(p["opened"])) == d and bool(p.get("observed")) == observed]

    def day_stop(self, g: dict, now: float) -> str | None:
        """'profit' / 'loss' once today's counted P&L hits the hard ₹ limit (user, 2026-12-08: ±₹2,500)."""
        r = self.realised_today(now)
        if g.get("max_daily_loss_inr") and -r >= g["max_daily_loss_inr"]:
            return "loss"
        if g.get("max_daily_profit_inr") and r >= g["max_daily_profit_inr"]:
            return "profit"
        return None

    def realised_today(self, now: float) -> float:
        return sum(p.get("pnl_inr", 0) for p in self.today_positions(now) if p["status"] == "closed")

    def check_guardrails(self, g: dict, sig: dict, now: float, at_creation: bool = False) -> list[str]:
        """Returns the violations that BLOCK. In advisory mode (guardrails.yaml `enforcement: advisory`, paper and
        signal modes only) only the kill switch, one-open-position and square-off block; the rest land in self.soft."""
        v = self._all_guardrails(g, sig, now, at_creation)
        if not advisory(g):
            self.soft = []
            return v
        hard_keys = ("kill switch", "signal_only", "already open", "square-off", "signal is ",
                     "daily loss limit", "daily profit target")  # user, 2026-12-08: ₹ day limits are hard stops
        self.soft = [x for x in v if not any(k in x for k in hard_keys)]
        return [x for x in v if any(k in x for k in hard_keys)]

    def _all_guardrails(self, g: dict, sig: dict, now: float, at_creation: bool = False) -> list[str]:
        v = []
        n = datetime.fromtimestamp(now, IST)
        if g.get("kill_switch"):
            v.append("kill switch is ON")
        if g.get("mode") == "signal_only" and not at_creation:
            v.append("mode is signal_only (no orders)")
        tp = self.today_positions(now)
        if g.get("max_trades_per_day", 2) and len(tp) >= g.get("max_trades_per_day", 2):  # 0 = no limit (user, 2026-12-10)
            v.append(f"max trades/day reached ({len(tp)})")
        # watched (observed) trades and counted trades never block each other (user, 2026-12-15: the watch-only opening
        # scalp must not stop a real S05 trade); within each group one at a time
        if sum(p["status"] == "open" and bool(p.get("observed")) == bool(sig.get("late"))
               for p in self.positions) >= g.get("max_open_positions", 1):
            v.append("a position is already open")
        r = self.realised_today(now)
        if g.get("max_daily_loss_inr", 1500) and -r >= g.get("max_daily_loss_inr", 1500):  # 0 = no day stop
            v.append(f"daily loss limit hit (₹{-r:.0f})")
        if g.get("max_daily_profit_inr") and r >= g["max_daily_profit_inr"]:
            v.append(f"daily profit target reached (₹{r:.0f}): done for the day")
        gap = g.get("min_minutes_between_trades", 0) * 60
        if gap and tp and now - max(p["opened"] for p in tp) < gap:
            v.append(f"less than {gap // 60} min since last trade")
        losses = [p for p in tp if p["status"] == "closed" and p.get("pnl_inr", 0) < 0]
        if losses and now - max(p["closed"] for p in losses) < g.get("cooldown_minutes_after_loss", 15) * 60:
            v.append("cooling down after a loss")
        if sig.get("lots", 1) > g.get("max_lots_per_trade", 2):
            v.append("lots exceed max_lots_per_trade")
        if (n.hour, n.minute) >= _hm(g.get("square_off_at", "15:20")):
            v.append("past square-off time")
        if not at_creation and sig.get("status") != "pending":
            v.append(f"signal is {sig.get('status')}")
        return v

    # ── positions ────────────────────────────────────────────────────────────
    def open_paper(self, sig: dict, now: float) -> dict:
        pos = {k: sig[k] for k in ("id", "contract", "trading_symbol", "side", "strike", "qty", "lots",
                                   "entry_premium", "target_premium", "sl_premium", "target_pts", "sl_pts",
                                   "index_sl", "index_target")}
        pos["target_on"] = sig.get("target_on", "index")
        pos["sl_on"] = sig.get("sl_on", "index")
        pos["quality"] = sig.get("quality")
        pos["setup"] = sig.get("setup")  # which setup took it (opening scalp card, 2026-12-15)
        for k in ("trail", "t1_premium", "target_kind"):  # trailing stop (2026-12-13): only trend-day trades carry `trail`
            if sig.get(k):
                pos[k] = sig[k]
        if pos.get("trail"):
            pos["sl_start"] = pos["sl_premium"]
        pos.update(kind="paper", observed=bool(sig.get("observed")), entry_spot=sig["spot"], entry_bar=sig["bar_time"], opened=now, status="open",
                   ltp=sig["entry_premium"], pnl_pts=0.0, pnl_inr=0.0)
        self.positions.insert(0, pos)
        self._j("paper_open", **pos)
        return pos

    def mark(self, chain: dict | None, bars_5m: list[dict], rules: dict, guard: dict, now: float) -> None:
        """Paper P&L from the option LTP in the chain; exits: premium target/SL, R10 candle exits, square-off."""
        ltp_by_sym = {}
        for r in (chain or {}).get("rows", []):
            for side in ("CE", "PE"):
                if r[side]["symbol"] and r[side].get("ltp") is not None:  # a missing price must not wipe the last good one
                    ltp_by_sym[r[side]["symbol"]] = r[side]["ltp"]
        closed = [b for b in bars_5m if b["t"] + 300 <= now]
        ex = {**rules.get("exits", {}), "square_off": guard.get("square_off_at", "15:20")}
        n = datetime.fromtimestamp(now, IST)
        past_sq = (n.hour, n.minute) >= _hm(ex["square_off"])
        obs_sq = rules.get("session", {}).get("observe_square_off", "15:29")  # user, 2026-12-10: watched trades close by 15:29
        past_obs = (n.hour, n.minute) >= _hm(obs_sq)
        st_cache = None
        for p in self.positions:
            if p["status"] != "open" or p["kind"] != "paper":
                continue
            if ex.get("sl_on") == "premium" and p.get("target_on") == "premium" and p.get("sl_on") != "premium":
                # user, 2026-12-09: stops are in OPTION points now; trades opened under the old NIFTY stop adopt it
                p["sl_on"] = "premium"
                p["sl_premium"] = round(max(p["entry_premium"] - float(ex.get("premium_sl_points", 20)), 0.05), 2)
            ltp = ltp_by_sym.get(p["trading_symbol"]) or p.get("ltp") or p["entry_premium"]
            p["ltp"] = ltp
            new_sl = exits.trail_update(p, ltp)
            if new_sl is not None:  # trailing stop moves up (never down); journaled so a restart keeps it
                p.update(sl_premium=new_sl, trailed=True)
                self._j("paper_update", id=p["id"], sl_premium=new_sl, trailed=True, trail_peak=p["trail_peak"])
            p["pnl_pts"] = round(ltp - p["entry_premium"], 2)
            p["pnl_inr"] = round(p["pnl_pts"] * p["qty"], 0)
            reason = None
            spot = (chain or {}).get("spot")
            if spot:
                p["spot_now"] = spot
            if ex.get("mode") == "fixed" and spot:
                sg = 1 if p["side"] == "CE" else -1
                if p.get("target_on") == "premium":
                    if ltp >= p["target_premium"]:
                        reason = f"target (+{ltp - p['entry_premium']:.1f} option pts)"
                    elif p.get("sl_on") == "premium":
                        if ltp <= p["sl_premium"]:
                            reason = (f"trailing stop ({ltp - p['entry_premium']:+.1f} option pts)" if p.get("trailed")
                                      else f"stop loss ({ltp - p['entry_premium']:.1f} option pts)")
                    elif sg * (spot - p["index_sl"]) <= 0:
                        reason = f"stop loss (NIFTY {spot:.0f}, −{ex.get('index_sl_points', 25)} pts)"
                elif sg * (spot - p["index_target"]) >= 0:
                    reason = f"target (NIFTY {spot:.0f}, +{ex.get('index_target_points', 20)} pts)"
                elif sg * (spot - p["index_sl"]) <= 0:
                    reason = f"stop loss (NIFTY {spot:.0f}, −{ex.get('index_sl_points', 25)} pts)"
            elif ltp >= p["target_premium"]:
                reason = "target"
            elif ltp <= p["sl_premium"]:
                reason = "stop loss"
            if not reason:
                ei = next((k for k, b in enumerate(closed) if b["t"] == p["entry_bar"]), None)
                if ei is not None:
                    for j in range(max(ei + 1, p.get("checked_to", ei) + 1), len(closed)):
                        p["checked_to"] = j
                        r, _ = exit_check(closed, ei, j, p["side"], -1e9 if p["side"] == "CE" else 1e9,
                                          1e9 if p["side"] == "CE" else -1e9, ex)
                        if r and r != "square_off":
                            reason = {"engulfing": "R10 engulfing candle"}.get(r, f"R10 {r.replace('_', ' ')} candles")
                            break
                        if ltp < p["entry_premium"] and not _is_scalp(p, rules):
                            if st_cache is None:
                                st_cache = _st_dirs(closed, rules)
                            why = trade_broken(closed, ei, j, p["side"], st_cache, ex.get("cut") or {})
                            if why:
                                reason = f"early cut ({ltp - p['entry_premium']:+.1f} option pts): {why}"
                                break
            if not reason and (past_obs if p.get("observed") else past_sq):
                reason = f"square-off {obs_sq if p.get('observed') else ex['square_off']}"
            if reason:
                p.update(status="closed", closed=now, exit_premium=ltp, exit_reason=reason, exit_spot=spot or p.get("spot_now"))
                self._j("paper_close", **p)


def _is_scalp(p: dict, rules: dict) -> bool:
    return any(x.get("id") == p.get("setup") and x.get("scalp") for x in rules.get("setups", []))


def _st_dirs(closed: list[dict], rules: dict) -> list:
    from .indicators import supertrend_dir
    st = rules.get("supertrend", {})
    return supertrend_dir(closed, st.get("period", 10), st.get("multiplier", 3))


def trade_broken(closed: list[dict], ei: int, j: int, side: str, st_dirs: list, cfg: dict) -> str | None:
    """EARLY CUT (user, 2026-12-15: "if the trade is not moving as expected, cut it; don't give the full stop loss").
    Checked on every 5-min close after entry while the premium is BELOW the buy price (S05 + indicator trades, not the
    scalp): the entry candle's low is broken (CALL; PUT: its high) AND the trend agrees it's over: Supertrend 5m turned
    against the trade OR NIFTY is back on the wrong side of today's 9:15 open. 135-day test: ₹1,07,800 → ₹1,18,200/lot,
    both halves better, 104 trades cut at −14.6 option pts on average instead of −25."""
    if not cfg.get("enabled"):
        return None
    b, e = closed[j], closed[ei]
    if ist_date(b["t"]) != ist_date(e["t"]):
        return None
    sg = 1 if side == "CE" else -1
    if not ((b["c"] < e["l"]) if sg == 1 else (b["c"] > e["h"])):
        return None
    broke = f"NIFTY closed {b['c']:.0f}, {'below' if sg == 1 else 'above'} the entry candle's {'low' if sg == 1 else 'high'} {e['l'] if sg == 1 else e['h']:.0f}"
    day = ist_date(b["t"])
    o = next(x["o"] for x in closed if ist_date(x["t"]) == day)
    st = st_dirs[j] if j < len(st_dirs) else None
    if st == -sg:
        return broke + ", and Supertrend 5m turned " + ("down" if sg == 1 else "up")
    if sg * (b["c"] - o) < 0:
        return broke + f", and NIFTY is back {'below' if sg == 1 else 'above'} today's 9:15 open {o:.0f}"
    return None


def moves(p: dict) -> dict:
    """Option points earned vs how far NIFTY moved for them (CALL: up, PUT: down = positive)."""
    out_px = p.get("exit_premium") if p["status"] == "closed" else p.get("ltp")
    sp_in, sp_out = p.get("entry_spot"), p.get("exit_spot") if p["status"] == "closed" else p.get("spot_now")
    sg = 1 if p["side"] == "CE" else -1
    return {"option_pts": round((out_px or p["entry_premium"]) - p["entry_premium"], 2),
            "nifty_in": sp_in, "nifty_out": sp_out,
            "nifty_move": round(sg * (sp_out - sp_in), 1) if sp_in and sp_out else None,
            "target_on": p.get("target_on", "index")}
