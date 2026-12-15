"""Nifty Options Desk — localhost server (Groww-only data).

Run:  ./run.sh   then open http://localhost:8000
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import catchup
from .glitches import Glitches
from . import charges as charges_mod
from . import chain as ch
from . import archive, gaps, manage, pulse, server_mode
from . import live as lt  # real Groww / Dhan orders (app/live.py); `live` here is the Groww data feed
from . import broker  # which broker this desk uses: Groww (default) or Dhan (user, 2026-12-14)
from . import dhan
from . import instrument as inst  # which instrument this desk trades (config/instruments.yaml)
from .groww_data import TF_SECONDS, GrowwFeed, GrowwMock, RealClock, is_market_open, parse_candles, parse_oi
from .groww_oauth import GROWW_CALLBACK, MCP_URL, GrowwOAuth
from datetime import datetime, time as dtime, timedelta

from .indicators import IST, ema, ist_date
from .mcp_client import MCPClient, MCPError
from .rules import Engine, Series, validate
from . import trading
from . import settings as settings_mod
from . import exits as exits_mod
from .trading import JOURNAL, Desk, journal, next_expiry
from .paths import DATA, SECRETS

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / "config"
PORT = 8000
KILL_FILE = DATA / "kill_switch.json"
BEHIND_GATEWAY = bool(os.environ.get("DESK_GATEWAY_TOKEN"))   # one desk per user, started by app/gateway.py

oauth = GrowwOAuth(redirect_uri=GROWW_CALLBACK)
mcp = MCPClient(MCP_URL, oauth.access_token)


def load(name: str) -> dict:
    d = yaml.safe_load((CFG / name).read_text()) or {}
    if name == "guardrails.yaml" and KILL_FILE.exists():  # each desk (user) has its own Stop-trading switch
        d["kill_switch"] = bool(d.get("kill_switch")) or bool(json.loads(KILL_FILE.read_text()).get("on"))
    # user, 2026-12-11: one desk per instrument, same rules in this instrument's points (app/instrument.py)
    if name == "rules.yaml":
        d = inst.rules(d)
    elif name == "guardrails.yaml":
        d = inst.guard(d)
    elif name == "groww_tools.yaml":
        d = inst.tools(d)
    return d


def _day_qty() -> int | None:
    g = load("guardrails.yaml")
    if not inst.IS_NIFTY and not inst.lot_size():
        return None  # lot size unknown until Groww's instrument list is loaded: don't rescale restored trades
    sz = (load("rules.yaml").get("sizing") or {})
    if sz.get("mode") == "capital":
        return None  # lots differ per trade (sized by capital): every trade keeps its own quantity
    return int(sz.get("lots", g.get("default_lots", 1))) * int(g.get("lot_size", 65))


def _live_ready():
    if not oauth.access_token():
        return False, "Groww not authorized: click Authorize with Groww"
    return True, ""


GLITCH = Glitches()
inst.load_cached()
live = GrowwFeed("groww", GLITCH.wrap(mcp.call_tool), RealClock(), lambda: load("groww_tools.yaml"), _live_ready)
# user, 2026-12-14: Dhan answers the same Groww tool calls (app/dhan.py), so the same feed code runs on Dhan data
DHAN_DATA = dhan.DhanData()
dhan_feed = GrowwFeed("dhan", GLITCH.wrap(DHAN_DATA.call_tool), RealClock(), lambda: load("groww_tools.yaml"), dhan.ready)


def real_feed() -> GrowwFeed:
    """The market-data feed of the broker chosen in the drop-down (practice days use GrowwMock instead)."""
    return dhan_feed if broker.current() == "dhan" else live


def auth_status() -> dict:
    """Is the chosen broker's data login usable? ({authorized, broker, label, …} for the header pill and the tabs.)"""
    if broker.current() == "dhan":
        ok, why = dhan.ready()
        return {"authorized": ok, "why": why, "broker": "dhan", "label": "Dhan", **dhan.status()}
    return {**oauth.status(), "broker": "groww", "label": "Groww"}


S = {"provider": real_feed(), "mock": None, "dry_done": False, "desk": Desk().restore_today(time.time(), _day_qty()), "candles": {"5m": [], "15m": []}, "chain": None, "chain_at": 0,
     "snapshot": {}, "chain_view": None, "last_eval_bar": None, "rules_errors": [], "status": "", "error": None,
     "last_update": None, "wake": 0, "day": str(ist_date(int(time.time())))}


def now() -> float:
    return S["provider"].clock.now()


def dry() -> bool:
    return S["provider"].name == "dryrun"


def effective_guard() -> dict:
    g = load("guardrails.yaml")
    if dry():
        g["mode"] = "paper"  # dry run never sends real orders
        g["kill_switch"] = False  # practice is simulation; the kill switch guards real days
    return g


async def tick() -> None:
    if not dry():
        rollover(time.time())
    p = S["provider"]
    ok, why = p.ready()
    S["status"] = why
    if not ok:
        return
    rules, guard = load("rules.yaml"), effective_guard()
    S["rules_errors"] = validate(rules)
    t = now()
    if not dry():
        gap = gaps.check(S, t)
        if gap:  # the Mac slept: settle open trades from Groww history before live prices touch them
            done = await gaps.close_open_trades(S, gap, guard.get("square_off_at", "15:00"),
                                                rules.get("session", {}).get("observe_square_off", "15:29"))
            S["gap_note"] = (f"Mac was asleep {_hm(gap[0])}–{_hm(gap[1])}: caught up from Groww history"
                             + (f" ({'; '.join(done)})" if done else ""))
            S["catchup_bar"] = None  # replay now, to adopt trades from the gap
    heavy = dry() or t - S.get("candles_at", 0) >= 10 * inst.PACE or not S["candles"]["5m"]
    try:
        if not heavy:
            raise _SkipCandles
        new = {tf: await p.candles(tf) for tf in TF_SECONDS}
        try:
            new["1m"] = await p.candles_1m()  # price action inside the entry candle
        except MCPError:
            new["1m"] = S["candles"].get("1m", [])
        try:
            new["fut5m"] = await p.futures_candles()  # volume for VWAP / volume surge (index has none)
        except MCPError:
            new["fut5m"] = S["candles"].get("fut5m", [])
        S["candles"] = new
        S["candles_at"] = t
        S["candle_note"] = None
    except _SkipCandles:
        pass
    except MCPError:
        if dry() or not S["candles"]["5m"]:
            raise
        await ltp_candles(p, t)  # Groww's history tool is down: keep going on live prices
    if dry() or t - S["chain_at"] > 20 * inst.PACE or S["chain"] is None:
        S["chain"], S["chain_at"] = await p.option_chain(), t
    if dry():
        pulse.record(S["chain"], t, save=False)
    # live: spot + strikes + pulse refresh in their own 2-s loop (price_loop), so slow candle/chain calls don't hold them up
    S["last_update"] = time.time()
    if dry() and datetime.fromtimestamp(t, IST).time() >= dtime(15, 31):
        S["mock"].clock.pause()  # practice day is over: freeze and show the summary
        S["dry_done"] = True
    desk: Desk = S["desk"]
    c5 = S["candles"]["5m"]
    if not dry() and any(p["status"] == "open" and p.get("kind") == "paper" for p in desk.positions):
        # user, 2026-12-10: in-trade rules (target +30 / early exit) from the pulse and the hour's trend
        pv = pulse.view(t) or {}
        sides = {w["mins"]: w.get("side") for w in pv.get("windows", []) if "mins" in w}
        for note in manage.apply(desk, t, sides, trend_now(t, rules), rules.get("manage", {}), (S["chain"] or {}).get("spot")):
            S["manage_log"] = (S.get("manage_log") or [])[-20:] + [note]
    desk.mark(S["chain"], c5, rules, guard, t)
    desk.expire(guard, t)
    if S["chain"] and S["chain"]["rows"]:
        sm = ch.summary(S["chain"])
        ccfg = rules.get("chain", {})
        S["chain_view"] = {"summary": sm, "checks": {sd: ch.checks(sd, sm, ccfg) for sd in ("CE", "PE")},
                           "band": ch.iv_band(sm["atm_iv"], ccfg, False)}
    if not dry() and c5:
        if not S.get("backfilled"):
            S["backfilled"] = backfill(t)  # past days with no archive yet (e.g. the desk was off at midnight)
        if (datetime.fromtimestamp(t, IST).time() >= dtime(*inst.CLOSE) and not S.get("archived")
                and (S.get("catchup") or {}).get("ready")):
            S["archived"] = archive_day(t)  # today's journal goes to History at 15:30 (rewritten at midnight)
    if S["rules_errors"] or not c5:
        return
    idx, hits, snap = Engine(rules).latest(S["candles"], t)
    S["snapshot"] = snap
    if idx is None:
        return
    S["last_eval_bar"] = c5[idx]["t"]
    if t - (c5[idx]["t"] + TF_SECONDS["5m"]) < 600:  # only fresh candles raise signals
        for h in hits:
            sig = desk.make_signal(h, S["chain"], rules, guard, t, c5[: idx + 1], catchup.option_bars)
            if sig and sig["status"] == "pending" and auto_paper(guard):
                auto_take(sig, guard, t)  # paper auto-trader: takes it (or skips it, with the reason) on its own
            elif sig and sig["status"] == "pending" and dry():
                S["mock"].clock.pause()  # dry run: hold the clock so you can review and approve
    if not dry():
        if S.get("live_since_day") != ist_date(int(t)):
            f = DATA / "live_since.json"  # first time the desk watched today, kept across restarts
            seen = json.loads(f.read_text()) if f.exists() else {}
            d = str(ist_date(int(t)))
            if d not in seen:
                f.parent.mkdir(exist_ok=True)
                f.write_text(json.dumps({d: t}))
            S["live_since_day"], S["live_since"], S["catchup"], S["catchup_bar"] = ist_date(int(t)), seen.get(d, t), None, None
        last_closed = next((b["t"] for b in reversed(c5) if b["t"] + 300 <= t), None)
        task = S.get("catchup_task")
        if last_closed and last_closed != S.get("catchup_bar") and (task is None or task.done()):
            S["catchup_bar"] = last_closed
            S["catchup_task"] = asyncio.create_task(refresh_catchup(rules, guard, t))
    if day_over(t) and not S.get("report_saved"):
        S["report_saved"] = save_report(t)


class _SkipCandles(Exception):
    pass


async def quick_prices(p) -> None:
    """2-second refresh of the live prices that matter (2 Groww get_ltp calls)."""
    ch_ = S["chain"]
    try:
        from .groww_data import _unwrap
        sargs, pick = inst.spot_call()
        raw = await p.call_tool("get_ltp", sargs)
        q = pick((_unwrap(raw) or {}).get("ltp_results") or {})
        if q and q.get("ltp"):
            ch_["spot"] = float(q["ltp"])
            S["spot_day"] = {"chg": q.get("day_change"), "pct": q.get("day_change_perc"), "t": time.time()}
        syms = {x["symbol"] for x in (S.get("watch") or {}).get("strikes", [])}
        syms |= {pos["trading_symbol"] for pos in S["desk"].positions if pos["status"] == "open"}
        syms |= pulse.pulse_symbols(ch_)  # premium pulse: 3 ITM CALLs + 3 ITM PUTs
        if syms:
            raw = await p.call_tool("get_ltp", {"segment": inst.I["segment"], "query_type": "fno",
                                                "search_queries": [inst.query_id(x) for x in sorted(syms)]})
            got = {inst.symbol_of(v): v.get("ltp") for v in ((_unwrap(raw) or {}).get("ltp_results") or {}).values()}
            for r in ch_["rows"]:
                for sd in ("CE", "PE"):
                    if got.get(r[sd].get("symbol")):
                        r[sd]["ltp"] = got[r[sd]["symbol"]]
        S["prices_at"] = time.time()
    except MCPError:
        pass  # keep the last prices; the 20-s chain refresh will catch up


async def ltp_candles(p, t: float) -> None:
    """Fallback when fetch_historical_candle_data fails: extend the last candles with Groww's live NIFTY price."""
    from .groww_data import _unwrap
    sargs, pick = inst.spot_call()
    raw = await p.call_tool("get_ltp", sargs)
    q = pick((_unwrap(raw) or {}).get("ltp_results") or {})
    if not q or not q.get("ltp"):
        raise MCPError("Groww history and live price both unavailable")
    px = float(q["ltp"])
    for tf, sec in TF_SECONDS.items():
        bars = S["candles"][tf]
        start = int(t) - int(t) % sec
        if bars and bars[-1]["t"] == start:
            b = bars[-1]
            b.update(h=max(b["h"], px), l=min(b["l"], px), c=px)
        elif not bars or bars[-1]["t"] < start:
            bars.append({"t": start, "o": px, "h": px, "l": px, "c": px, "v": 0})
    S["candle_note"] = S.get("candle_note") or f"Groww's candle history is failing; candles since {_hm(t)} are built from live prices every 10 s."


def freeze_replay(res: dict, t: float) -> dict:
    """Once the replay has found a CLOSED trade it stays in today's history (user, 2026-12-08): later replays use a newer
    option-chain snapshot (Groww keeps no OI history) and could otherwise drop it. Kept in data/catchup/<date>.json.
    Every trade is shown at the current lot size."""
    path = DATA / "catchup" / f"{ist_date(int(t))}.json"
    old = json.loads(path.read_text()) if path.exists() else []
    key = lambda x: (x["buy_time"], x["side"])  # noqa: E731
    new_closed = [x for x in res.get("trades", []) if x["status"] == "closed"]
    keep = {key(x): x for x in old}
    for x in new_closed:
        keep[key(x)] = x
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(keep.values(), key=key), indent=1, default=str))
    live_keys = {key(x) for x in res.get("trades", [])}
    trades = res.get("trades", []) + [dict(x, frozen=True) for k, x in keep.items() if k not in live_keys]
    qty = _day_qty()
    for x in trades:
        if x.get("qty") and x["qty"] != qty:
            px = x.get("sell") if x.get("sell") is not None else x.get("ltp")
            x["qty"], x["pnl_inr"] = qty, round((px - x["buy"]) * qty) if px is not None else 0
    res["trades"] = sorted(trades, key=lambda x: x["buy_time"])
    return res


async def refresh_catchup(rules: dict, guard: dict, t: float) -> None:
    """Replay today from 9:15 with Groww history (see app/catchup.py)."""
    try:
        S["catchup"] = freeze_replay(await catchup.run(S["provider"].call_tool, S["candles"], S["chain"], rules, guard, t,
                                                       S.get("live_since"), auto_take), t)
        added = gaps.adopt_replay_trades(S)
        if added:
            S["gap_note"] = (S.get("gap_note") or "Mac was asleep") + f" · trades taken while asleep: {', '.join(added)}"
    except Exception as e:  # noqa: BLE001
        S["catchup"] = {"ready": False, "why": f"{type(e).__name__}: {e}"[:300]}


def auto_paper(guard: dict) -> bool:
    """Automatic trading exists ONLY for paper trades. Live modes never auto-trade."""
    return guard.get("mode") == "paper" and bool(guard.get("auto_trade"))


def auto_take(sig: dict, guard: dict, t: float, desk: Desk | None = None) -> None:
    desk = desk or S["desk"]
    # Size like a risk manager: the stop loss must fit inside what's left of today's loss limit.
    budget = (guard.get("max_daily_loss_inr") or 1e9) + min(0.0, desk.realised_today(t))  # 0 = no day stop
    per_lot = sig["sl_pts"] * sig["lot_size"]
    fit = int(budget // per_lot) if per_lot > 0 else sig["lots"]
    if fit < sig["lots"] and trading.advisory(guard):
        sig["auto_note"] = f"advisory: stop-loss risk ₹{per_lot * sig['lots']:,.0f} exceeds the ₹{budget:,.0f} loss budget left today"
    elif fit < sig["lots"]:
        if fit <= 0:
            sig.update(status="skipped", skip_reason=f"stop loss risk ₹{per_lot:,.0f}/lot is more than the ₹{budget:,.0f} loss budget left today")
            desk._j("auto_skip", id=sig["id"], reason=sig["skip_reason"])
            return
        sig["auto_note"] = f"sized down {sig['lots']}→{fit} lot so the stop loss fits the daily loss limit"
        sig.update(lots=fit, qty=fit * sig["lot_size"])
        sig.update(reward_inr=round(sig["target_pts"] * sig["qty"]), risk_inr=round(sig["sl_pts"] * sig["qty"]),
                   capital_needed=round(sig["entry_premium"] * sig["qty"]))
    v = desk.check_guardrails(guard, sig, t)
    if desk.soft:
        sig["auto_note"] = "; ".join(filter(None, [sig.get("auto_note"), "advisory: " + "; ".join(desk.soft)]))
    if sig.get("late"):
        v = v + [sig.get("watch_why") or "after the 12:15 entry window"]
    if guard.get("kill_switch"):
        # user, 2026-12-11: Stop trading is a HARD stop: no paper trade, no live order, not even a watched one
        sig.update(status="skipped", skip_reason="trading is stopped (Start trading again to resume)")
        return
    if v and (desk.day_stop(guard, t) or guard.get("kill_switch") or sig.get("late")) and guard.get("mode") == "paper" \
            and guard.get("observe_after_stop", True) \
            and all("daily loss limit" in x or "daily profit target" in x or "kill switch" in x or "entry window" in x
                    or (sig.get("late") and (x == sig.get("watch_why") or "past square-off" in x)) for x in v):
        # user, 2026-12-08: trading is stopped (₹ day stop or Stop button) but keep watching every setup:
        # paper-track the signal, NOT counted in the day's P&L
        why = ("the day stop" if desk.day_stop(guard, t) else "you pressed Stop trading" if guard.get("kill_switch")
               else (sig.get("watch_why") or "the 12:15 entry window"))
        sig.update(status="observed", observed=True, skip_reason="; ".join(v))
        pos = desk.open_paper(sig, t)
        pos.update(auto=True, note=f"{why if why.startswith(('after', 'outside')) else 'after ' + why}: observed only, not counted")
        return
    if v:
        sig.update(status="skipped", skip_reason="; ".join(v))
        desk._j("auto_skip", id=sig["id"], reason=sig["skip_reason"])
        return
    sig["status"] = "approved"
    pos = desk.open_paper(sig, t)
    pos.update(auto=True, note=sig.get("auto_note"))
    if desk is S["desk"] and not dry():   # the real desk (not a replay): tell the user at once, even off-screen
        _notify(f"{'🟢 CALL' if sig['side'] == 'CE' else '🔴 PUT'} · BUY {sig['contract']} at ₹{sig['entry_premium']:.2f}",
                f"SL ₹{sig['sl_premium']:.2f} · Target ₹{sig['target_premium']:.2f} · {sig.get('lots', 1)} lot")


def _notify(title: str, msg: str) -> None:
    """Mac notification with sound (user, 2026-12-13: every trade the desk takes pops up, so it can be placed by hand
    if the automatic order fails). Off on a hosted server."""
    import subprocess, sys as _sys
    if _sys.platform != "darwin" or os.environ.get("DESK_HOSTED") or os.environ.get("DESK_PASSWORD"):
        return
    try:
        q = lambda s: s.replace('"', "'")[:200]  # noqa: E731
        subprocess.Popen(["osascript", "-e", f'display notification "{q(msg)}" with title "{q(inst.NAME + " desk: " + title)}" '
                                              f'sound name "Glass"'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def trade_alerts(desk: Desk, t: float) -> list[dict]:
    """User, 2026-12-13: every counted trade the desk takes today, ready to place BY HAND if the automatic order can't go
    out (API down, token changed, Groww rejected it). Newest first. `action`: placed (Groww took the order) · manual
    (Live is ON but the order was not placed: do it yourself) · paper (Live is OFF) · pending (Live is ON, order not
    sent yet)."""
    today = datetime.fromtimestamp(t, IST).date()
    sigs = {s["id"]: s for s in desk.signals}
    sw = lt.switch()
    live_on = sw.get("on", False) and lt.configured()
    live_since = sw.get("since") or 0
    hm = lambda x: datetime.fromtimestamp(x, IST).strftime("%H:%M") if x else None  # noqa: E731
    bn = lt.BN()
    out = []
    for p in desk.positions:
        if p.get("observed") or p.get("kind") != "paper" or datetime.fromtimestamp(p.get("opened", 0), IST).date() != today:
            continue
        s = sigs.get(p["id"], {})
        L = p.get("live") or {}
        st = L.get("state")
        if st in ("entry_sent", "filled", "protected", "exit_sent", "closed"):
            action, why = "placed", {"entry_sent": f"BUY order sent to {bn}", "filled": f"bought on {bn} at ₹{L.get('fill')}",
                                     "protected": f"bought on {bn} at ₹{L.get('fill')}, target + stop placed "
                                                  f"({'Super Order' if L.get('broker') == 'dhan' else 'OCO'})",
                                     "exit_sent": f"SELL order sent to {bn}", "closed": f"closed on {bn}"}[st]
        elif st in ("failed", "skipped"):
            action, why = "manual", f"NOT placed on {bn}: {L.get('why') or st}"
        elif st == "exit_failed":
            action, why = "manual", f"{bn} rejected the SELL 3 times: close it yourself in the {bn} app"
        elif live_on and p["status"] == "open" and p.get("opened", 0) >= live_since and t - p.get("opened", t) > 30:
            action, why = "manual", f"Live is ON but no order went to {bn} within 30 s"
        elif live_on and p["status"] == "open" and p.get("opened", 0) >= live_since:
            action, why = "pending", f"sending to {bn}…"
        elif live_on and p.get("opened", 0) >= live_since:   # closed, but no order ever went to the broker
            action, why = "manual", f"Live was ON but no order went to {bn}"
        elif live_on:
            action, why = "paper", "paper trade (opened before Live was switched ON): place it yourself if you want it real"
        else:
            action, why = "paper", "paper trade (Live is OFF): place it yourself if you want it real"
        out.append({"id": p["id"], "side": p["side"], "contract": p["contract"], "symbol": p.get("trading_symbol"),
                    "strike": p.get("strike"), "expiry": s.get("expiry"), "expiry_day": s.get("expiry_day"),
                    "buy_at": s.get("entry_premium", p["entry_premium"]), "fill": L.get("fill"),
                    "sl": p["sl_premium"], "sl_pts": p.get("sl_pts"), "target": p["target_premium"], "target_pts": p.get("target_pts"),
                    "target_why": s.get("target_why"), "trailing": bool(p.get("trail")),
                    "lots": p.get("lots", 1), "qty": p.get("qty"), "lot_size": s.get("lot_size"), "setup": s.get("setup"),
                    "spot": p.get("entry_spot"), "opened": p.get("opened"), "time": hm(p.get("opened")), "status": p["status"],
                    "ltp": p.get("ltp"), "exit_reason": p.get("exit_reason"), "exit_premium": p.get("exit_premium"),
                    "closed": p.get("closed"), "closed_time": hm(p.get("closed")), "action": action, "action_why": why,
                    "live_state": st})
    return out[:6]


def feed_alert(t: float) -> dict | None:
    """Groww data has stopped while the market is open: the desk can't see new setups (user, 2026-12-13)."""
    if dry() or not is_market_open(t):
        return None
    why = None
    au = auth_status()
    if not au["authorized"]:
        why = (au.get("why") or "Dhan is not connected") if au["broker"] == "dhan" else \
            "Groww is not authorised (login expired): click Authorize with Groww"
    elif S["error"]:
        why = f"desk error: {S['error'][:160]}"
    elif S["last_update"] and t - S["last_update"] > 90:
        why = f"no {au['label']} data for {int((t - S['last_update']) // 60)} min {int((t - S['last_update']) % 60)} s"
    return {"why": why, "since": S["last_update"]} if why else None


def day_over(t: float) -> bool:
    if dry():
        return bool(S["dry_done"])
    n = datetime.fromtimestamp(t, IST)
    return n.weekday() < 5 and (n.hour, n.minute) >= inst.CLOSE and bool(S["desk"].today_positions(t) or S["desk"].signals)


def charges(p: dict) -> float:
    """Total Groww/NSE charges for one round trip (estimate; rates in config/charges.yaml)."""
    return charges_mod.for_position(p)["total"]


def day_report(t: float) -> dict:
    desk: Desk = S["desk"]
    today = ist_date(int(t))
    pos = list(reversed(desk.today_positions(t)))
    sigs = [x for x in reversed(desk.signals) if ist_date(int(x["created"])) == today]
    def cnt(side, done):  # bought = opened, sold = closed
        return sum(p["side"] == side and (p["status"] == "closed" if done else True) for p in pos)
    gross = round(sum(p["pnl_inr"] for p in pos))
    cost = round(sum(charges(p) for p in pos))
    obs = list(reversed(desk.today_positions(t, observed=True)))
    trades = [{"side": p["side"], "contract": p["contract"], "symbol": p["trading_symbol"], "qty": p["qty"],
               "observed": bool(p.get("observed")), "buy_time": _hm(p["opened"]), "buy": p["entry_premium"],
               "sell_time": _hm(p["closed"]) if p["status"] == "closed" else None,
               "sell": p.get("exit_premium"), "reason": p.get("exit_reason"), "pnl_inr": p["pnl_inr"],
               "auto": p.get("auto", False), "note": p.get("note"), **trading.moves(p)} for p in pos + obs]
    not_taken = [{"time": _hm(x["created"]), "side": x["side"], "status": x["status"],
                  "why": "; ".join(x.get("filtered_by") or x.get("blocked_by") or [x.get("skip_reason") or x["status"]])}
                 for x in sigs if x["status"] not in ("approved", "observed")]
    return {"date": str(today), "practice": dry(), "mode": effective_guard().get("mode"),
            "call_bought": cnt("CE", False), "call_sold": cnt("CE", True),
            "put_bought": cnt("PE", False), "put_sold": cnt("PE", True),
            "wins": sum(p["status"] == "closed" and p["pnl_inr"] > 0 for p in pos),
            "losses": sum(p["status"] == "closed" and p["pnl_inr"] <= 0 for p in pos),
            "gross_inr": gross, "charges_inr": cost, "net_inr": gross - cost, "trades": trades, "not_taken": not_taken,
            "observed": obs_block(obs)}


def _nm(x: dict) -> str:
    return f"{x['nifty_move']:+.0f} ({x['nifty_in']:.0f}→{x['nifty_out']:.0f})" if x.get("nifty_move") is not None else "-"


def save_report(t: float) -> str:
    r = day_report(t)
    out = DATA / "reports"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{r['date']}-practice-{'call' if S['mock'].scenario == 'bull' else 'put'}" if r["practice"] else r["date"]
    (out / f"{name}.json").write_text(json.dumps(r, indent=2, default=str))
    L = [f"# Paper trading report: {r['date']}{' (practice)' if r['practice'] else ''}", "",
         f"CALL: {r['call_bought']} bought, {r['call_sold']} sold · PUT: {r['put_bought']} bought, {r['put_sold']} sold",
         f"Won {r['wins']} · Lost {r['losses']} · Gross ₹{r['gross_inr']:+,} · Charges ≈ ₹{r['charges_inr']:,} · Net ≈ ₹{r['net_inr']:+,}", "",
         "| Side | Contract | Qty | Buy | Sell | Option pts | NIFTY moved | Exit reason | P&L |", "|---|---|---|---|---|---|---|---|---|"]
    for x in r["trades"]:
        L.append(f"| {x['side']} | {x['contract']} | {x['qty']} | {x['buy_time']} ₹{x['buy']:.2f} | "
                 f"{(x['sell_time'] or '-')} ₹{(x['sell'] or 0):.2f} | {x['option_pts']:+.1f} | {_nm(x)} | "
                 f"{(x['reason'] or 'open') + (' · OBSERVED after day stop, not counted' if x['observed'] else '')} | ₹{x['pnl_inr']:+,.0f} |")
    o = r["observed"]
    if o["trades"]:
        L += ["", f"After the day stop the desk kept watching (not counted): {o['trades']} trades · won {o['wins']} · "
                  f"lost {o['losses']} · ₹{o['net']:+,} booked" + (f" · open ₹{o['open_pnl']:+,}" if o["open"] else "")]
    cu = None  # user, 2026-12-10: no "missed" trades: the report lists only what the desk took
    if cu and cu.get("ready"):
        a = cu["all_day"]
        L += ["", f"## If the desk had run all day from 9:15 (desk was on from {cu['live_since'] or '-'})",
              f"CALL: {a['call_bought']} bought, {a['call_sold']} sold · PUT: {a['put_bought']} bought, {a['put_sold']} sold · "
              f"Won {a['wins']} · Lost {a['losses']} · Net ≈ ₹{a['net_inr']:+,}", ""]
        L += [f"- {'MISSED ' if x['missed'] else ''}{x['side']} {x['contract']} ×{x['qty']}: bought {x['buy_time']} ₹{x['buy']:.2f}, "
              f"sold {x['sell_time'] or '-'} ₹{(x['sell'] or x['ltp']):.2f} ({x['reason'] or 'open'}) "
              f"option {x['option_pts']:+.1f} pts · NIFTY moved {_nm(x)} · ₹{x['pnl_inr']:+,.0f}" for x in cu["trades"]]
        L += ["", "Assumptions: " + " ".join(cu["assumptions"])]
    if r["not_taken"]:
        L += ["", "Setups not traded:"] + [f"- {x['time']} {x['side']}: {x['status']}: {x['why']}" for x in r["not_taken"]]
    D = None if r["practice"] else day_verdict(t, load("rules.yaml"), (tl := day_timeline(t)),
                                               hour_boxes(t, load("rules.yaml"), tl), first_hour_box(t, load("rules.yaml")))
    if D:
        clean = lambda x: x.replace("**", "")  # noqa: E731
        L[2:2] = (["## Day verdict: " + D["verdict"], clean(D["reason"]) + ".", "", "How the day went:"]
                  + [f"- {clean(x)}" for x in D["story"]] + ["", "Trades:"] + [f"- {clean(x)}" for x in D["trades"]]
                  + ["", "What went right / wrong:"] + [f"- {clean(x)}" for x in D["pointers"]] + ["", "## Trade by trade"]
                  + [ln for r_ in tl.get("rows", []) for ln in
                     ([f"", f"**{r_['in']} {'CALL' if r_['side'] == 'CE' else 'PUT'} {r_['contract']}** ({r_['kind']}, ₹{r_['pnl_inr']:+,})"]
                      + [f"- {clean(x)}" for x in trade_review(r_, t, hour_boxes(t, load('rules.yaml'), tl), first_hour_box(t, load('rules.yaml')))])]
                  + ["", "## Details", ""])
    (out / f"{name}.md").write_text("\n".join(L) + "\n")
    journal("day_report", **{k: v for k, v in r.items() if k not in ("trades", "not_taken")})
    return name


async def loop() -> None:
    while True:
        try:
            await tick()
            S["error"] = None
            if not dry():
                GLITCH.ok("desk")
        except Exception as e:  # noqa: BLE001 — keep running, show the error in the UI
            S["error"] = f"{type(e).__name__}: {e}"[:400]
            if not dry():
                GLITCH.fail("desk", S["error"])
        S["wake"] = time.time() + (1 if dry() else (2 if is_market_open(time.time()) else 30))
        while time.time() < S["wake"]:
            await asyncio.sleep(0.25)


async def callback_listener() -> None:
    """Listens on Groww's allow-listed redirect (localhost:52155/oauth/callback) and forwards to /auth/callback."""
    import uvicorn
    from urllib.parse import urlparse
    from fastapi import FastAPI as _F

    cb = _F()
    path = urlparse(GROWW_CALLBACK).path

    @cb.get(path)
    async def _forward(request: Request):
        return RedirectResponse(f"http://localhost:{PORT}/auth/callback?{request.url.query}")

    port = urlparse(GROWW_CALLBACK).port
    servers = [uvicorn.Server(uvicorn.Config(cb, host=h, port=port, log_level="warning")) for h in ("127.0.0.1", "::1")]
    for srv in servers:
        srv.install_signal_handlers = lambda: None
    await asyncio.gather(*(srv.serve() for srv in servers), return_exceptions=True)


async def price_loop() -> None:
    """User, 2026-12-09: NIFTY spot, watched/ITM strike premiums and the premium pulse every 2 s, all market hours."""
    while True:
        t0 = time.time()
        try:
            if not dry() and S["chain"] and is_market_open(t0):
                await quick_prices(S["provider"])
                pulse.record(S["chain"], time.time())
        except Exception:  # noqa: BLE001 — the main loop shows errors; prices just retry next round
            pass
        await asyncio.sleep(max(0.2, 2 * inst.PACE - (time.time() - t0)))


async def live_loop() -> None:
    """User, 2026-12-11: mirror counted paper trades into real Groww orders (app/live.py), every 2 s."""
    while True:
        try:
            if not dry():
                await lt.sync(S["desk"], time.time(), effective_guard())
        except Exception as e:  # noqa: BLE001 — shown on the desk; never stops the loop
            lt.STATE["last_error"] = f"{type(e).__name__}: {e}"
        await asyncio.sleep(2)


@contextlib.asynccontextmanager
async def lifespan(_app):
    live_task = asyncio.create_task(live_loop())
    task = asyncio.create_task(loop())
    price_task = asyncio.create_task(price_loop())
    # on the Mac a local listener catches Groww's localhost redirect; a hosted desk uses paste-back instead
    # behind the gateway, the gateway owns that listener
    cb_task = asyncio.create_task(callback_listener() if not (server_mode.ON or BEHIND_GATEWAY) else asyncio.sleep(0))
    yield
    task.cancel()
    live_task.cancel()
    price_task.cancel()
    cb_task.cancel()


app = FastAPI(title="Nifty Options Desk", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.middleware("http")(server_mode.guard)


class _ShowInstrument:
    """User, 2026-12-11: on the BANK NIFTY / SENSEX / NATURAL GAS desks, text that says NIFTY says that instrument,
    and links/forms in the desk's own pages keep ?i=<instrument> so the gateway sends them back to this desk."""
    TYPES = (b"application/json", b"text/html", b"javascript", b"text/markdown", b"text/plain")
    LINK = re.compile(rb'((?:href|action|src)=")(/[^"#]*)"')

    def __init__(self, app_):
        self.app = app_

    def _links(self, body: bytes) -> bytes:
        q = f"i={inst.KEY}".encode()
        return self.LINK.sub(lambda m: m.group(1) + m.group(2) + (b"&" if b"?" in m.group(2) else b"?") + q + b'"'
                             if b"i=" not in m.group(2) else m.group(0), body)

    async def __call__(self, scope, receive, send):
        if inst.IS_NIFTY or scope["type"] != "http" or scope.get("path") in ("/static/inst.js", "/api/brief"):
            return await self.app(scope, receive, send)
        start, chunks = {}, []

        async def grab(msg):
            if msg["type"] == "http.response.start":
                start.update(msg)
                return
            chunks.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            body = b"".join(chunks)
            hdrs = [(k, v) for k, v in start.get("headers", []) if k.lower() not in (b"content-length", b"etag", b"last-modified")]
            ctype = next((v for k, v in hdrs if k.lower() == b"content-type"), b"")
            if any(x in ctype for x in self.TYPES):
                body = inst.show(body)
                if b"text/html" in ctype:
                    body = self._links(body)
                hdrs = [(k, v) for k, v in hdrs if k.lower() != b"cache-control"] + [(b"cache-control", b"no-store")]
            await send({**start, "headers": hdrs + [(b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, grab)


app.add_middleware(_ShowInstrument)
if server_mode.ON and not BEHIND_GATEWAY:  # hosted: compress JSON (state is ~67 KB → ~12 KB) to stay inside the free data allowance
    from fastapi.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.get("/login", response_class=HTMLResponse)
def login_get():
    return server_mode.login_page() if server_mode.auth_on() else RedirectResponse("/")


@app.post("/login")
async def login_post(request: Request):
    return await server_mode.login_post(request) if server_mode.auth_on() else RedirectResponse("/", 303)


@app.get("/api/me")
def api_me(request: Request):
    u = getattr(request.state, "user", None) or {"name": "local", "role": "admin"}
    return {**u, "login": server_mode.auth_on()}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-store"})


# ── Groww authorization ──────────────────────────────────────────────────────
@app.get("/auth/login")
async def auth_login():
    try:
        if server_mode.ON:
            return server_mode.groww_paste_page(await oauth.authorize_url())
        return RedirectResponse(await oauth.authorize_url())
    except Exception as e:  # noqa: BLE001
        return HTMLResponse(f"<h3>Could not start Groww login</h3><pre>{e}</pre><a href='/'>back</a>", 502)


@app.get("/auth/callback")
async def auth_callback(request: Request):
    q = request.query_params
    if "error" in q:
        return HTMLResponse(f"<h3>Groww login cancelled</h3><pre>{q.get('error')}: {q.get('error_description', '')}</pre><a href='/'>back</a>", 400)
    try:
        await oauth.handle_callback(q["code"], q["state"])
        mcp.reset()
        journal("groww_authorized")
        S["wake"] = 0
    except Exception as e:  # noqa: BLE001
        return HTMLResponse(f"<h3>Groww login failed</h3><pre>{e}</pre><a href='/'>back</a>", 400)
    return RedirectResponse("/")


@app.post("/auth/paste")
async def auth_paste(request: Request):
    """Hosted desk: finish the Groww login from the pasted localhost address (see app/server_mode.py)."""
    q = server_mode.parse_pasted(str((await server_mode.form(request)).get("url", "")))
    if "error" in q:
        return server_mode.groww_paste_page(await oauth.authorize_url(), f"Groww said: {q.get('error')}")
    if not q.get("code") or not q.get("state"):
        return server_mode.groww_paste_page(await oauth.authorize_url(), "That address has no login code. Copy the whole address after logging in.")
    try:
        await oauth.handle_callback(q["code"], q["state"])
        mcp.reset()
        journal("groww_authorized")
        S["wake"] = 0
    except Exception as e:  # noqa: BLE001
        return server_mode.groww_paste_page(await oauth.authorize_url(), f"Login failed: {e}. Start again with a fresh login.")
    return RedirectResponse("/", 303)


@app.post("/auth/logout")
def auth_logout():
    oauth.logout()
    mcp.reset()
    return {"ok": True}


@app.get("/api/groww/tools")
async def groww_tools():
    try:
        tools = await mcp.list_tools(refresh=True)
    except MCPError as e:
        raise HTTPException(401, str(e))
    return {"server": mcp.server_info, "tools": [
        {"name": t["name"], "description": t.get("description", ""), "input_schema": t.get("inputSchema")} for t in tools]}


@app.post("/api/groww/call")
async def groww_call(body: dict = Body(...)):
    """Read-only passthrough for exploring Groww tools. Order-type tools are refused here."""
    name = body.get("tool", "")
    if any(w in name.lower() for w in ("order", "place", "modify", "cancel", "exit", "buy", "sell")):
        raise HTTPException(403, "Order-type tools can only run through Approve on a signal.")
    try:
        return {"result": await mcp.call_tool(name, body.get("arguments", {}))}
    except MCPError as e:
        raise HTTPException(400, str(e))


# ── dry run ──────────────────────────────────────────────────────────────────
def _build_mock(scenario: str, speed: float, base: float = 25900.0) -> GrowwMock:
    """Find a scripted session where the price rules fire, then place OI walls so R4–R6 also pass."""
    rules = load("rules.yaml")
    eng = Engine(rules)
    mock = GrowwMock(scenario, speed, base)
    side = "CE" if scenario == "bull" else "PE"
    end_of_day = mock.clock.start + 7 * 3600
    def accept(m: GrowwMock) -> bool:
        cs = {tf: parse_candles(m._t_fetch_historical_candle_data({"interval_in_minutes": TF_SECONDS[tf] // 60}, end_of_day))
              for tf in TF_SECONDS}
        # futures candles too (VWAP / volume rules): without them no setup can ever pass
        cs["fut5m"] = parse_candles(m._t_fetch_historical_candle_data(
            {"interval_in_minutes": 5, "segment": "FNO", "company_name": "Nifty futures"}, end_of_day))
        series = {tf: Series(c, rules) for tf, c in cs.items()}
        for i, b in enumerate(cs["5m"]):
            if ist_date(b["t"]) != m.day:
                continue
            hits = [h for h in eng.evaluate_at(series, i) if h["side"] == side]
            if hits:
                m.set_levels(hits[0]["spot"])
                t_sig = b["t"] + 300
                oi = parse_oi(m._t_get_open_interest_analysis({}, t_sig))
                rows = [{"strike": k, "CE": {"oi": c, "iv": None}, "PE": {"oi": p, "iv": None}}
                        for k, c, p in zip(oi["strikes"], oi["ce_oi"], oi["pe_oi"])]
                sm = ch.summary({**oi, "rows": rows})
                return all(c["pass"] for c in ch.checks(side, sm, rules.get("chain", {})))
        return False

    mock.build(accept)
    mock.clock.real0 = time.time()
    return mock


@app.post("/api/dryrun/start")
def dryrun_start(body: dict = Body(default={})):
    if not inst.IS_NIFTY:
        raise HTTPException(400, "The practice run (dry run) is on the Nifty tab only.")
    scenario = body.get("scenario", "bull")
    speed = float(body.get("speed", 120))
    base = (S["chain"] or {}).get("spot") if not dry() else None  # start the mock near the real Nifty level
    mock = _build_mock(scenario, speed, float(base or 25900))
    feed = GrowwFeed("dryrun", mock.call_tool, mock.clock, lambda: load("groww_tools.yaml"))
    S.update(provider=feed, mock=mock, dry_done=False, desk=Desk(journal_on=False), candles={"5m": [], "15m": []}, chain=None, chain_at=0,
             snapshot={}, chain_view=None, last_eval_bar=None, status="", wake=0, report_saved=None)
    return {"ok": True, "scenario": scenario, "speed": speed, "seed": mock.seed,
            "support": mock.support, "resistance": mock.resistance}


@app.post("/api/dryrun/control")
def dryrun_control(body: dict = Body(...)):
    """pause | resume | speed (float) | jump ("HH:MM" sim time today)."""
    if not dry():
        raise HTTPException(409, "not in dry run")
    c = S["mock"].clock
    if body.get("action") == "pause":
        c.pause()
    elif body.get("action") == "resume":
        c.resume()
    if "speed" in body:
        c.start, c.real0, c.speed = c.now(), time.time(), float(body["speed"])
    if "jump" in body:
        h, m = map(int, body["jump"].split(":"))
        d = S["mock"].day
        from datetime import datetime as _dt
        from .indicators import IST as _IST
        c.jump(_dt(d.year, d.month, d.day, h, m, tzinfo=_IST).timestamp())
    return {"ok": True, "now": c.now(), "paused": c.frozen is not None, "speed": c.speed}


@app.post("/api/dryrun/stop")
def dryrun_stop():
    S.update(provider=real_feed(), mock=None, dry_done=False, desk=Desk().restore_today(time.time(), _day_qty()), candles={"5m": [], "15m": []}, chain=None, chain_at=0,
             snapshot={}, chain_view=None, last_eval_bar=None, wake=0, report_saved=None)
    return {"ok": True}


# ── plain-language summary & "what to do now" ───────────────────────────────
def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def day_summary(t: float) -> dict:
    desk: Desk = S["desk"]
    today = ist_date(int(t))
    sigs = [x for x in desk.signals if ist_date(int(x["created"])) == today]
    real = [x for x in sigs if x.get("strike")]            # passed ALL rules → a tradeable signal
    filtered = [x for x in sigs if x["status"] == "filtered"]  # price rules passed, option-chain rules said no
    pos = desk.today_positions(t)
    closed = [p for p in pos if p["status"] == "closed"]
    wins = [p for p in closed if p["pnl_inr"] > 0]
    losses = [p for p in closed if p["pnl_inr"] <= 0]
    open_p = [p for p in pos if p["status"] == "open"]
    return {
        "call_signals": sum(x["side"] == "CE" for x in real), "put_signals": sum(x["side"] == "PE" for x in real),
        "filtered_call": sum(x["side"] == "CE" for x in filtered), "filtered_put": sum(x["side"] == "PE" for x in filtered),
        "trades": len(pos), "wins": len(wins), "losses": len(losses),
        "profit_booked": round(sum(p["pnl_inr"] for p in wins)), "loss_booked": round(sum(p["pnl_inr"] for p in losses)),
        "net": round(sum(p["pnl_inr"] for p in closed)), "open_pnl": round(sum(p["pnl_inr"] for p in open_p)),
        "observed": obs_block(desk.today_positions(t, observed=True)),
        "trade_rows": [{"id": p["id"], "side": p["side"], "contract": p["contract"], "symbol": p["trading_symbol"],
                        "qty": p["qty"], "in": _hm(p["opened"]), "out": _hm(p["closed"]) if p["status"] == "closed" else None,
                        "entry": p["entry_premium"], "exit": p.get("exit_premium"), "ltp": p.get("ltp"),
                        "target": p["target_premium"], "sl": p["sl_premium"], "pts": p["pnl_pts"], "inr": p["pnl_inr"],
                        "status": p["status"], "reason": p.get("exit_reason"), "observed": bool(p.get("observed")),
                        **trading.moves(p)}
                       for p in sorted(pos + desk.today_positions(t, observed=True), key=lambda p: p["opened"])],
    }


def _with_day_counts(sm: dict, tl: dict) -> dict:
    """CALL / PUT signals = every trade in the day table (taken + missed while the desk was off + watched),
    so the tiles match the table (user, 2026-12-08). Live-only counts stay as live_call_signals / live_put_signals."""
    rows = tl.get("rows", [])
    sm["live_call_signals"], sm["live_put_signals"] = sm["call_signals"], sm["put_signals"]
    sm["call_signals"] = sum(r["side"] == "CE" for r in rows)
    sm["put_signals"] = sum(r["side"] == "PE" for r in rows)
    sm["missed_trades"] = sum(r["kind"] == "missed" for r in rows)
    return sm


def _quality(p: dict) -> dict:
    """STRONG / NORMAL / WEAK for a trade (computed from today's candles for trades opened before the label existed)."""
    if p.get("quality"):
        return p["quality"]
    if p.get("entry_bar") and S["candles"].get("5m"):
        from .context import trade_context
        p["quality"] = trade_context(S["candles"]["5m"], p["entry_bar"], p["side"])
    return p.get("quality") or {}


def day_timeline(t: float) -> dict:
    """ONE list of every trade the rules produced today, 9:15–15:20 (user, 2026-12-08):
    missed = replay while the desk was off · taken = counted paper/live trades · watched = after the day's ₹ stop."""
    desk: Desk = S["desk"]
    rows = []
    def row(kind, p):
        return {"kind": kind, "side": p["side"], "contract": p["contract"], "qty": p["qty"],
                "in": _hm(p["opened"]), "out": _hm(p["closed"]) if p["status"] == "closed" else None,
                "buy": p["entry_premium"], "sell": p.get("exit_premium") if p["status"] == "closed" else p.get("ltp"),
                "status": p["status"], "reason": p.get("exit_reason"), "pnl_inr": round(p.get("pnl_inr") or 0),
                "quality": _quality(p).get("label"), "target": p.get("target_premium"), "stop": p.get("sl_premium"),
                "manage": p.get("manage_note"), "extended": bool(p.get("extended")),
                **trading.moves(p)}

    def money(r):  # money put in, charges split like a contract note, net after charges
        r["money_in"] = round(r["buy"] * r["qty"])
        r["charges"] = charges_mod.breakdown(r["buy"] * r["qty"], (r["sell"] if r["sell"] is not None else r["buy"]) * r["qty"])
        r["net_inr"] = round(r["pnl_inr"] - r["charges"]["total"])
        return r
    for p in desk.today_positions(t):
        rows.append(row("taken", p))
    for p in desk.today_positions(t, observed=True):
        rows.append(row("watched", p))
    cu = None if dry() else S.get("catchup")
    # user, 2026-12-10: nothing called "missed": the journal shows only the trades the desk itself took (counted) and
    # watched (after 14:30). Replay trades are not listed; while the Mac slept they are adopted as real trades (gaps.py).
    if False and cu and cu.get("ready"):
        def mins(hm):
            return int(hm[:2]) * 60 + int(hm[3:5])
        live_rows = list(rows)
        for x in cu["trades"]:
            # the replay is today with TODAY's rules; any replay trade the desk didn't actually take is "missed"
            if any(r["side"] == x["side"] and abs(mins(r["in"]) - mins(x["buy_time"])) <= 5 for r in live_rows):
                continue
            if True:
                watch = bool(x.get("observed"))  # replay says watch-only (off day / after window / after stop): not counted
                rows.append({"kind": "watched" if watch else "missed",
                             "why": ("watch only, not counted" if watch else "desk off" if x["missed"] else "not taken live"),
                             "side": x["side"], "contract": x["contract"], "qty": x["qty"],
                             "in": x["buy_time"], "out": x["sell_time"], "buy": x["buy"], "sell": x["sell"] or x["ltp"],
                             "status": x["status"], "reason": x["reason"], "pnl_inr": round(x["pnl_inr"] or 0),
                             "quality": x.get("quality"), "sig": x.get("sig"),
                             "target": (x.get("raw") or {}).get("target_premium"), "stop": (x.get("raw") or {}).get("sl_premium"),
                             **{k: x.get(k) for k in ("option_pts", "nifty_in", "nifty_out", "nifty_move")}})
    rows = [money(r) for r in sorted(rows, key=lambda r: r["in"])]
    def tot(rs):
        c = [r for r in rs if r["status"] == "closed"]
        ch_ = {k: round(sum(r["charges"][k] for r in rs), 2) for k in ("brokerage", "stt", "exchange", "sebi", "ipft", "stamp", "gst", "total")}
        return {"trades": len(rs), "wins": sum(r["pnl_inr"] > 0 for r in c), "losses": sum(r["pnl_inr"] <= 0 for r in c),
                "net": sum(r["pnl_inr"] for r in c), "open": sum(r["status"] == "open" for r in rs),
                "open_pnl": sum(r["pnl_inr"] for r in rs if r["status"] == "open"),
                "money_max": max((r["money_in"] for r in rs), default=0),      # trades run one at a time: the most you need
                "money_total": sum(r["money_in"] for r in rs), "charges": ch_,
                "net_after": round(sum(r["pnl_inr"] for r in rs) - ch_["total"])}
    return {"rows": rows, "all": tot(rows), **{k: tot([r for r in rows if r["kind"] == k]) for k in ("taken", "missed", "watched")},
            "live_since": (cu or {}).get("live_since"), "replay_ready": bool(cu and cu.get("ready")),
            "replay_note": None if dry() or (cu and cu.get("ready")) else (cu or {}).get("why") or "Replaying today from 9:15…",
            "not_taken": (cu or {}).get("not_taken", []), "assumptions": (cu or {}).get("assumptions", [])}


def obs_block(ps: list[dict]) -> dict:
    """Trades the desk kept watching after the day's ₹ stop (not counted in the day's P&L)."""
    closed = [p for p in ps if p["status"] == "closed"]
    return {"trades": len(ps), "wins": sum(p["pnl_inr"] > 0 for p in closed), "losses": sum(p["pnl_inr"] <= 0 for p in closed),
            "net": round(sum(p["pnl_inr"] for p in closed)), "open_pnl": round(sum(p["pnl_inr"] for p in ps if p["status"] == "open")),
            "open": next(({"contract": p["contract"], "entry": p["entry_premium"], "ltp": p["ltp"], "pts": p["pnl_pts"],
                           "inr": p["pnl_inr"]} for p in ps if p["status"] == "open"), None)}


PLAIN = {  # failed rule → what the desk is waiting for, in plain words
    "room_up gte": "NIFTY has used most of today's usual range: only {vs} pts of room up (needs {bs})",
    "room_down gte": "NIFTY has used most of today's usual range: only {vs} pts of room down (needs {bs})",
    "rsi_14 lte": "RSI too hot ({v:.0f}): waiting for a pullback", "rsi_14 gte": "momentum too weak (RSI {v:.0f})",
    "ext_atr lte": "price has run too far from EMA 20: waiting for a pullback",
    "pullback gt": "waiting for a dip to the 9 EMA and a fresh green candle",
    "pullback lt": "waiting for a bounce to the 9 EMA and a fresh red candle",
    "adx gte": "trend not strong enough yet (ADX {v:.0f})", "pdi gt": "trend direction not confirmed (DI)",
    "mdi gt": "trend direction not confirmed (DI)", "close gt orb_high": "not above the opening range yet",
    "close lt orb_low": "not below the opening range yet", "close gt vwap": "futures below VWAP",
    "close lt vwap": "futures above VWAP", "macd_hist": "MACD not confirming",
    "supertrend_dir": "Supertrend not aligned", "ema_": "EMAs not stacked in this direction yet",
}


def _plain(c: dict) -> str:
    key = f"{c['a']} {c['op']} {c.get('b') or ''}".strip()
    for k, msg in PLAIN.items():
        if key.startswith(k) or k in key:
            try:
                b, v = c.get("b"), float(c.get("a_val") or 0)
                b = b if isinstance(b, (int, float)) else 0
                f = lambda x: f"{x:.0f}" if abs(x) >= 20 else f"{x:.2f}".rstrip("0").rstrip(".")  # noqa: E731
                return msg.format(v=v, b=b, vs=f(v), bs=f(b))
            except (TypeError, ValueError):
                return msg
    return f"{c['a']} {c['op']} {c.get('b', '')}"


def watch_view(t: float, rules: dict, guard: dict) -> dict:
    """The big-box summary: which side the market favours, the 3 strikes being watched, what's still missing."""
    snap, chain_, cv = S["snapshot"] or {}, S["chain"], S["chain_view"]
    st = snap.get("strength")
    if not st or not chain_ or not cv:
        return {}
    ce, pe = st["core_CE"], st["core_PE"]  # the 10 core indicators; MACD and volume are optional
    lean = "CE" if ce >= 7 and ce - pe >= 4 else "PE" if pe >= 7 and pe - ce >= 4 else None
    opt = [x for x in st["items"] if x["optional"]]
    out = {"lean": lean, "ce": ce, "pe": pe, "total": st["core_total"], "spot": chain_.get("spot"),
           "optional_note": " · ".join(f"{x['name'].split(' (')[0]}: {'✓' if x['vote'] == lean else '—'}" for x in opt) if lean else ""}
    sm = {**cv["summary"], "spot": chain_.get("spot") or cv["summary"]["spot"]}
    if lean:
        bad = [c for c in cv["checks"][lean] if not c["pass"] and c["rule"] in ("R4 PCR", "R5 OI")]
        out["chain_ok"] = not bad
        out["chain_note"] = "Option chain agrees" if not bad else "Option chain disagrees: " + "; ".join(c["detail"] for c in bad)
        # closest enabled setup for this side → what's missing
        ss = [v for k, v in snap.items() if k != "strength" and v.get("side") == lean]
        best = max(ss, key=lambda v: v["passed"] / max(v["total"], 1), default=None)
        if best:
            out["waiting"] = list(dict.fromkeys(_plain(c) for c in best["conditions"] if not c["pass"] and not c.get("optional")))[:2]
            out["ready_pct"] = round(100 * best["passed"] / max(best["total"], 1))
    sides = [lean] if lean else ["CE", "PE"]
    step = rules.get("option", {}).get("strike_step", 50)
    atm = min((r["strike"] for r in chain_["rows"]), key=lambda k: abs(k - sm["spot"]))
    rows = {r["strike"]: r for r in chain_["rows"]}
    pick = None
    if lean:
        expiry_day = sm.get("expiry") == str(datetime.fromtimestamp(t, IST).date())
        band = ch.iv_band(sm["atm_iv"], rules.get("chain", {}), expiry_day)
        opt = ch.pick_strike(chain_, {**sm, "atm": atm}, lean, band, {**rules.get("chain", {}), "strike_step": step,
                             "premium_target_points": rules.get("exits", {}).get("premium_target_points", 20)},
                             guard.get("max_premium_per_unit_inr"))
        pick = opt and opt["strike"]
        out["band"] = band
    strikes = []
    if lean and opt and opt.get("candidates") and rules.get("chain", {}).get("strike_pick") in ("move", "fastest"):
        # ITM only: the strikes the picker weighed, each with the NIFTY move it needs for +20
        for c in opt["candidates"][:3]:
            leg = rows.get(c["strike"], {}).get(lean, {})
            strikes.append({"strike": c["strike"], "side": lean, "kind": f"ITM {c['itm_by']}", "ltp": c["ltp"],
                            "delta": c["delta"], "symbol": leg.get("symbol"), "pick": c["strike"] == pick,
                            "move_needed": c["move_needed"]})
        sides = []
    for sd in sides:
        sg = 1 if sd == "CE" else -1
        for kind, k in ((("ITM", atm - sg * step), ("ATM", atm), ("OTM", atm + sg * step)) if lean else (("ATM", atm),)):
            leg = rows.get(k, {}).get(sd)
            if leg and leg.get("symbol"):
                strikes.append({"strike": k, "side": sd, "kind": kind, "ltp": leg.get("ltp"), "delta": leg.get("delta"),
                                "symbol": leg["symbol"], "pick": k == pick and sd == lean})
    out["strikes"] = strikes
    ex = rules.get("exits", {})
    p_ = next((x for x in strikes if x["pick"]), None)
    if p_ and p_["ltp"]:
        d = abs(p_["delta"] or 0.5)
        lot = chain_.get("lot_size") or guard.get("lot_size", 65)
        lots = (rules.get("sizing") or {}).get("lots", guard.get("default_lots", 1))
        out["plan"] = {"contract": f"NIFTY {p_['strike']} {lean}", "symbol": p_["symbol"], "entry": p_["ltp"],
                       "move_needed": p_.get("move_needed"),
                       "target": round(p_["ltp"] + (ex.get("premium_target_points", 20) if ex.get("target_on") == "premium"
                                                    else d * ex.get("index_target_points", 20)), 1),
                       "sl": round(max(p_["ltp"] - d * ex.get("index_sl_points", 25), 0.05), 1),
                       "lots": lots, "qty": lots * lot}
    S["watch"] = out
    return out


def guide(t: float, guard: dict, rules: dict) -> dict:
    """One plain-language instruction for right now."""
    desk: Desk = S["desk"]
    n = datetime.fromtimestamp(t, IST)
    hm = (n.hour, n.minute)
    live = not dry()
    sess = rules.get("session", {})
    start = tuple(map(int, sess.get("no_entry_before", "09:40").split(":")))
    end = tuple(map(int, sess.get("no_entry_after", "11:00").split(":")))
    if live and S["status"]:
        return {"tone": "idle", "title": f"Connect {lt.BN()} first", "lines": [S["status"]]}
    if day_over(t) and not any(p["status"] == "open" for p in desk.positions):
        r = day_report(t)
        return {"tone": "done", "title": ("Practice day finished" if dry() else "Day closed") + f": net ≈ ₹{r['net_inr']:+,}",
                "report": True,
                "lines": [f"CALL: {r['call_bought']} bought, {r['call_sold']} sold  ·  PUT: {r['put_bought']} bought, {r['put_sold']} sold",
                          f"Won {r['wins']} · Lost {r['losses']} · Gross ₹{r['gross_inr']:+,} · Charges ≈ ₹{r['charges_inr']:,} · Net ≈ ₹{r['net_inr']:+,}",
                          f"Full report saved in data/reports/{S.get('report_saved') or r['date']}.md"
                          ]}
    stop = desk.day_stop(guard, t)
    if stop and not any(p["status"] == "open" for p in desk.today_positions(t)):
        r, o = desk.realised_today(t), obs_block(desk.today_positions(t, observed=True))
        lim = guard["max_daily_profit_inr" if stop == "profit" else "max_daily_loss_inr"]
        lines = [f"Hard stop at {'+' if stop == 'profit' else '−'}₹{lim:,}: no more counted trades today. Today's P&L stays {_rs(r)}."]
        if o["trades"]:
            lines.append(f"Tracked since the stop: {o['trades']} trade{'s' if o['trades'] != 1 else ''} · won {o['wins']} · lost {o['losses']} · ₹{o['net']:+,} (not counted)")
        return {"tone": "win" if stop == "profit" else "loss",
                "title": f"{'✅' if stop == 'profit' else '⛔'} Day done: {_rs(r)} ({'profit' if stop == 'profit' else 'loss'} stop)",
                "lines": lines, "watching": watching_box(t, rules, guard, desk)}
    pend = next((x for x in desk.signals if x["status"] == "pending" and x.get("strike")), None)
    if pend:
        tracking = dry() or guard.get("mode") == "paper"
        exp = pend["created"] + guard.get("signal_valid_seconds", 120)
        return {"tone": "signal", "title": f"✅ BUY NOW: {pend['contract']}", "signal_id": pend["id"], "tracking": tracking,
                "lines": [f"1. In Groww, BUY {pend['qty']} qty ({pend['lots']} lot) of {pend['trading_symbol']} — LIMIT order at ₹{pend['entry_premium']:.2f}",
                          f"2. Book profit at ₹{pend['target_premium']:.2f}  (+{pend['target_pts']:.1f} pts = +₹{pend['reward_inr']:,.0f})",
                          f"3. Stop loss at ₹{pend['sl_premium']:.2f}  (−{pend['sl_pts']:.1f} pts = −₹{pend['risk_inr']:,.0f})"]
                         + ([f"Target: {pend['target_why']}"] if pend.get("target_why") else [])
                         + ([f"Lots: {pend['lots_why']}"] if pend.get("lots_why") else [])
                         + [f"Decide by {_hm(exp)} — the signal expires after that." + (" (Practice clock is paused until you choose.)" if dry() else "")],
                "warnings": pend.get("warnings", []), "quality": pend.get("quality")}
    op = next((p for p in desk.positions if p["status"] == "open"), None)
    if op:
        if op.get("ltp") is None:  # price briefly missing from Groww: show the entry, never crash the page
            op.update(ltp=op["entry_premium"], pnl_pts=0.0, pnl_inr=0.0)
        op["pnl_pts"] = op.get("pnl_pts") or 0.0
        op["pnl_inr"] = op.get("pnl_inr") or 0.0
        sign = "+" if op["pnl_pts"] >= 0 else ""
        lv = (op.get("live") or {}).get("state")
        # user, 2026-12-11: with Live ON say LIVE, not PAPER (the paper engine still decides; Groww holds the real trade)
        who = (f"🔴 LIVE TRADE ({lt.BN()})" if lv in ("entry_sent", "filled", "protected", "exit_sent") else
               "LIVE TRADE NOT SENT (paper only)" if lv in ("failed", "skipped") else
               "AUTO PAPER TRADE" if op.get("auto") else ("PAPER TRADE" if op["kind"] == "paper" else "IN TRADE"))
        return {"tone": "trade", "title": f"{who}: BOUGHT {op['contract']}",
                "lines": [f"Now ₹{op['ltp']:.2f}  ({sign}{op['pnl_pts']:.2f} pts, {sign}₹{op['pnl_inr']:,.0f}) — bought at ₹{op['entry_premium']:.2f}",
                          f"Book profit at ₹{op['target_premium']:.2f} (+{op['target_pts']:.0f} option pts)  ·  " + (f"Stop loss at ₹{op['sl_premium']:.2f} (−{op['entry_premium'] - op['sl_premium']:.0f} option pts)" if op.get("sl_on") == "premium" else f"Stop loss: NIFTY {op['index_sl']:.0f}"),
                          (f"NIFTY {op['entry_spot']:.0f} → {op['spot_now']:.0f} ({(1 if op['side'] == 'CE' else -1) * (op['spot_now'] - op['entry_spot']):+.0f} pts) for {op['pnl_pts']:+.1f} option pts. "
                           if op.get("spot_now") and op.get("entry_spot") else "")
                          + f"The desk exits at the target, the stop or {guard.get('square_off_at', '15:00')}."
                          + (f"  ({op['note']})" if op.get("note") else ""),
                          manage_line(op, rules)], "quality": _quality(op) or None,
                "watching": next_entry_box(t, rules, guard, in_trade=True)}
    last = next((p for p in desk.positions if p["status"] == "closed"), None)
    if last and t - last["closed"] < 60:  # user, 2026-12-10: flash the result for 1 minute, then it lives in the journal
        good = last["pnl_inr"] > 0
        real = last["kind"] == "live" or (live and not last.get("auto"))  # you hold it in Groww: tell you to sell
        llv = (last.get("live") or {}).get("state")
        what = (f"SELL {last['qty']} qty of {last['trading_symbol']} in {lt.BN()} now" if real else
                f"🔴 LIVE: SOLD {last['contract']} on {lt.BN()}" if llv in ("closed", "protected", "exit_sent") else
                f"{'Auto paper: ' if last.get('auto') else ''}SOLD {last['contract']}")
        return {"tone": "exit" if real else ("win" if good else "loss"),
                "title": f"EXIT — {last['exit_reason']}" if real else (f"Profit booked: +₹{last['pnl_inr']:,.0f}" if good else f"Loss booked: ₹{last['pnl_inr']:,.0f}"),
                "lines": [what, f"₹{last['entry_premium']:.2f} → ₹{last['exit_premium']:.2f}  ({last['pnl_pts']:+.2f} pts, ₹{last['pnl_inr']:+,.0f})  · reason: {last['exit_reason']}"],
                "watching": next_entry_box(t, rules, guard, in_trade=False)}
    if live and not is_market_open(t):
        return {"tone": "idle", "title": "Market closed", "lines": [f"{inst.I['exchange']} opens {OPEN_L} on the next trading day; entries {rules.get('session', {}).get('no_entry_before', '09:35')}–{rules.get('session', {}).get('no_entry_after', '14:30')}, every open trade closed at {guard.get('square_off_at', '15:00')} ({OPEN_L}–{rules.get('session', {}).get('no_entry_before', '09:20')} is watching only).",
                "The day's trades and report stay below."]}
    friendly = {"max trades": "You've taken today's maximum number of trades.", "loss limit": "Daily loss limit reached: stop for today.",
                "profit target": "Daily profit target reached: well done, stop for today.", "kill switch": "You pressed “Stop trading today”. Click “Start trading again” (top right) to resume."}
    stops = [msg for v in desk.check_guardrails(guard, {"lots": 1}, t, at_creation=True)
             for k, msg in friendly.items() if k in v]
    if stops:
        return {"tone": "done", "title": "Trading stopped for today", "lines": stops,
                "watching": watching_box(t, rules, guard, desk)}
    bias_at = rules.get("day_bias", {}).get("at", "09:30")
    bh = tuple(map(int, bias_at.split(":")))
    if hm < bh:
        w = watch_view(t, rules, guard)
        now_s = (f"Right now: CALL {w['ce']}/{w['total']} · PUT {w['pe']}/{w['total']} indicators" if w else "Waiting for the first candles…")
        return {"tone": "wait", "title": f"👀 Watching mode {OPEN_L}–{bh[0]}:{bh[1]:02d}: collecting data, no signals",
                "lines": [now_s, f"At {bh[0]}:{bh[1]:02d} the desk decides the day: 🟢 GREEN (CALL) or 🔴 RED (PUT).",
                          f"From {bh[0]}:{bh[1]:02d}: a buy check on every closed 5-min candle until {end[0]}:{end[1]:02d}."],
                "watch": w or None}
    if hm < start:
        return {"tone": "wait", "title": f"Day decided at {bias_at}: first action candle closes {start[0]}:{start[1]:02d}",
                "lines": [f"Signals on every closed 5-min candle from {start[0]}:{start[1]:02d} to {end[0]}:{end[1]:02d}."]}
    chop = day_choppy(t, rules)
    if chop and chop["choppy"] and not any(p["status"] == "open" and not p.get("observed") for p in desk.today_positions(t)):
        # the numbers are in the 9:15–10:30 tile above: one box only (user, 2026-12-09: no repeats)
        wb = watching_box(t, rules, guard, desk)
        return {"tone": "wait", "title": "🌀 Choppy day: no new counted trades · 👁 still watching",
                "lines": wb["lines"], "watch": wb["watch"]}
    count_days = sorted({d for x in rules.get("setups", []) if x.get("enabled", True) is not False for d in (x.get("days") or [])})
    if count_days and n.strftime("%a") not in count_days and not dry():
        # only when a setup lists `days` (watch-only on other days); the user chose every day (2026-12-09), so unused now
        return {"tone": "wait", "title": f"👁 WATCH-ONLY DAY ({n.strftime('%A')})",
                "lines": [f"Your rules count trades only on {' / '.join(count_days)} (82% in the 60-day test; other days 65%).",
                          "Setups today are paper-tracked as observed and NOT counted in the day's P&L."],
                "watching": watching_box(t, rules, guard, desk)}
    if hm > end:
        took = desk.today_positions(t)
        if not took:
            return {"tone": "done", "title": "NO-TRADE DAY",
                    "lines": [f"No setup passed all the rules between 9:15 and {end[0]}:{end[1]:02d}. Sitting out is part of the plan."],
                    "watching": watching_box(t, rules, guard, desk)}
        return {"tone": "done", "title": f"Entry window closed at {end[0]}:{end[1]:02d}",
                "lines": [f"No new entries after {end[0]}:{end[1]:02d} (hard). An open trade is managed until target, stop or {guard.get('square_off_at', '15:00')}, when everything is closed."],
                "watching": watching_box(t, rules, guard, desk)}
    w = watch_view(t, rules, guard)
    if not w:
        return {"tone": "watch", "title": "Reading the market…", "lines": ["Waiting for Groww candles and the option chain."]}
    if w["lean"]:
        name = "CALL" if w["lean"] == "CE" else "PUT"
        title = f"Now: {'🟢' if w['lean'] == 'CE' else '🔴'} {name} side is strong: {w[w['lean'].lower()]} of {w['total']} indicators agree"
        if w.get("optional_note"):
            title += f"  (optional: {w['optional_note']})"
        lines = [("Ready to BUY? Not yet: " + " · ".join(w.get("waiting") or ["waiting for the entry candle"])),
                 w["chain_note"] if not w.get("chain_ok") else ""]
    else:
        title = f"Now: ⚪ no clear side: CALL {w['ce']}/{w['total']} · PUT {w['pe']}/{w['total']}"
        lines = ["No trade until one side is clearly stronger."]
    lines.append(line_15m(t, rules))
    return {"tone": "watch", "title": title, "lines": [x for x in lines if x], "watch": w,
            "foot": f"Checking every 2 s · buy checks {start[0]}:{start[1]:02d}–{end[0]}:{end[1]:02d} on each closed 5-min candle"}


def still_watching(t: float, rules: dict, guard: dict, obs: dict) -> tuple[list[str], dict | None]:
    """After a stop or after 12:15 the desk keeps watching: what side is strong, which strikes, what's missing, and the
    trade it is tracking now (not counted)."""
    w = watch_view(t, rules, guard) or None
    lines = []
    if obs.get("open"):
        x = obs["open"]
        lines.append(f"👁 Tracking now (not counted): {x['contract']} bought ₹{x['entry']:.2f}, now ₹{x['ltp']:.2f} "
                     f"({x['pts']:+.1f} pts, ₹{x['inr']:+,.0f})")
    if w and w.get("lean"):
        name = "CALL" if w["lean"] == "CE" else "PUT"
        lines.append(f"{'🟢' if w['lean'] == 'CE' else '🔴'} {name} side strong: {w[w['lean'].lower()]} of {w['total']} indicators. "
                     "Next setup needs: " + " · ".join(w.get("waiting") or ["the next closed 5-min candle"]))
    elif w:
        lines.append(f"⚪ No clear side: CALL {w['ce']}/{w['total']} · PUT {w['pe']}/{w['total']}")
    sess = rules.get("session", {})
    lines.append(f"Checking every closed 5-min candle until {sess.get('observe_until', '15:00')}. "
                 "Trades found now are paper-tracked in the table, not counted.")
    return lines, w


def _rs(x: float) -> str:
    """₹ with the sign in front: +₹1,300 / −₹2,538."""
    return f"{'+' if x > 0 else '−' if x < 0 else ''}₹{abs(x):,.0f}"


def next_entry_box(t: float, rules: dict, guard: dict, in_trade: bool) -> dict | None:
    """User, 2026-12-10: the watching box never goes away: during a trade and right after one closes the desk keeps
    reading the indicators, strikes and trend for the next entry."""
    w = watch_view(t, rules, guard)
    if not w or not is_market_open(t):
        return None
    if w["lean"]:
        name = "CALL" if w["lean"] == "CE" else "PUT"
        lines = [f"{'🟢' if w['lean'] == 'CE' else '🔴'} {name} side strong: {w[w['lean'].lower()]} of {w['total']} indicators. "
                 "Next setup needs: " + " · ".join(w.get("waiting") or ["the next closed 5-min candle"])]
    else:
        lines = [f"⚪ No clear side: CALL {w['ce']}/{w['total']} · PUT {w['pe']}/{w['total']}"]
    lines.append(line_15m(t, rules))
    lines.append("A trade is open: the next entry is taken once it closes (one trade at a time)." if in_trade
                 else "Ready for the next entry on the next closed 5-min candle that passes all the rules.")
    return {"title": "👁 Watching for the next entry", "lines": [x for x in lines if x], "watch": w}


def watching_box(t: float, rules: dict, guard: dict, desk: Desk) -> dict:
    lines, w = still_watching(t, rules, guard, obs_block(desk.today_positions(t, observed=True)))
    return {"title": "👁 Still watching the market (not counted)", "lines": lines, "watch": w}


def day_choppy(t: float, rules: dict) -> dict | None:
    """The 10:30 choppy-day call on today's live candles (None before 10:30 or when switched off)."""
    c5 = S["candles"].get("5m") or []
    if not c5 or not rules.get("choppy_day", {}).get("enabled"):
        return None
    idx = max((i for i, b in enumerate(c5) if b["t"] + 300 <= t), default=None)
    if idx is None or ist_date(c5[idx]["t"]) != ist_date(int(t)):
        return None
    return Engine(rules).choppy({"5m": Series(c5, rules)}, idx)


def first_hour_box(t: float, rules: dict) -> dict | None:
    """User, 2026-12-09: a second fixed verdict for 9:15–10:30: TRENDY GREEN / TRENDY RED / CHOPPY.
    5-min: the tested choppy rule (net move 9:15 open → 10:30 close vs the hour's high–low range) and the direction;
    15-min: the 5 fifteen-minute candles 9:15–10:30 + 15-min Supertrend at 10:30 as the confirmation."""
    cc = rules.get("choppy_day", {})
    n_c = int(cc.get("candles", 15))
    day = ist_date(int(t))
    # tile appears at 9:30 (after the opening tile) and follows the live candle until its verdict at 10:30
    c5 = [b for b in (S["candles"].get("5m") or []) if ist_date(b["t"]) == day and b["t"] <= t][:n_c]
    if not c5 or t < c5[0]["t"] + 900:
        return None
    done = len(c5) == n_c and c5[-1]["t"] + 300 <= t
    last, hi, lo = (c5[-1]["c"], max(b["h"] for b in c5), min(b["l"] for b in c5)) if done else _so_far(c5, t)
    net = last - c5[0]["o"]
    rng = hi - lo
    eff = abs(net) / rng if rng else 0.0
    green5 = sum(b["c"] > b["o"] for b in c5)
    end_t = c5[0]["t"] + n_c * 300  # 10:30
    all15 = [b for b in (S["candles"].get("15m") or []) if b["t"] + 900 <= min(t, end_t)]
    c15 = [b for b in all15 if ist_date(b["t"]) == day]
    green15 = sum(b["c"] > b["o"] for b in c15)
    st15 = Series(all15, rules).get("supertrend_dir")[-1] if len(all15) > 20 else None
    side = "CE" if net > 0 else "PE"
    agree15 = None
    if c15:
        votes = (green15 - (len(c15) - green15)) * (1 if side == "CE" else -1)
        agree15 = (votes > 0) + ((st15 or 0) * (1 if side == "CE" else -1) > 0)  # 0, 1 or 2 of 2
    choppy = eff < float(cc.get("min_efficiency", 0.35))
    if not done:
        verdict, advice = None, f"Watching: verdict at {cc.get('at', '10:30')}."
    elif choppy:
        verdict = "🌀 CHOPPY DAY"
        advice = ("No clear trend in the first hour: consider not trading today (the desk takes no new counted trades)."
                  if cc.get("enabled") else "No clear trend in the first hour: trades are still taken on the rules (user, 2026-12-10).")
    else:
        verdict = "📈 TRENDY DAY · GREEN (CALL side)" if side == "CE" else "📉 TRENDY DAY · RED (PUT side)"
        advice = ("15-min chart confirms: trend trades on this side are favoured." if agree15 == 2 else
                  "15-min chart only partly confirms: trade the rules, size carefully." if agree15 == 1 else
                  "15-min chart does NOT confirm yet: be careful.")
    reason = _hour_reason("choppy" if choppy else ("green" if net > 0 else "red"), net, rng) if done else None
    # user, 2026-12-10: no bare timer until 10:30. From 9:45 (30 min of data) show a running "so far" verdict on the
    # same rule; it updates every candle and the FINAL verdict (and the 10:30 choppy-day rule) is still taken at 10:30
    live = live_reason = None
    upto = _hm(min(t, c5[-1]["t"] + 300))
    if not done and t >= c5[0]["t"] + 1800:
        live = "🌀 CHOPPY so far" if choppy else ("📈 TRENDY · GREEN so far" if net > 0 else "📉 TRENDY · RED so far")
        live_reason = _hour_reason("choppy" if choppy else ("green" if net > 0 else "red"), net, rng)
    return {"done": done, "verdict": verdict, "advice": advice, "reason": reason, "live_verdict": live,
            "live_reason": live_reason, "upto": upto, "observe_until": _hm(c5[0]["t"] + 1800), "net": round(net, 1), "range": round(rng, 1),
            "efficiency": round(eff, 2), "need": float(cc.get("min_efficiency", 0.35)), "green5": green5, "n5": len(c5),
            "green15": green15, "n15": len(c15), "st15": st15, "high": hi, "low": lo, "at": cc.get("at", "10:30")}


def _hour_reason(kind: str, net: float, rng: float) -> str:
    """One plain sentence (user, 2026-12-09: keep it simple, why trendy / neutral / choppy). **x** = bold."""
    if kind in ("green", "red"):
        return (f"NIFTY {'rose' if net > 0 else 'fell'} **{abs(net):.0f} pts** and kept most of its **{rng:.0f}-pt** swing "
                f"({abs(net) / rng:.0%}) → **clear trend {'up' if net > 0 else 'down'}**")
    if kind == "neutral":
        return (f"NIFTY ended only **{net:+.0f} pts** after a **{rng:.0f}-pt** swing ({abs(net) / rng:.0%}) "
                f"→ **slow drift, no clear trend**")
    return (f"NIFTY swung **{rng:.0f} pts** up and down but ended just **{net:+.0f} pts** "
            f"({abs(net) / rng if rng else 0:.0%}) → **choppy, no direction**")


def _short_why(why: str) -> str:
    w = why or ""
    if "CHOPPY" in w:
        return "choppy day (no counted trades after 10:30)"
    if "PRICE ACTION" in w:
        return "weak price action on the entry candle"
    if "already open" in w:
        return "a trade was already open"
    if "entry window" in w or "after the" in w:
        return "outside the entry window"
    return w[:60]


def _trade_line(r: dict) -> str:
    side = "CALL" if r["side"] == "CE" else "PUT"
    res = ("open" if r.get("status") == "open" else
           f"{'won' if (r.get('pnl_inr') or 0) > 0 else 'lost'} ₹{abs(r.get('pnl_inr') or 0):,.0f}")
    if r["kind"] == "watched":
        return f"👁 {r['in']} {side}: watched only, not counted ({res})"
    return f"✅ {r['in']} {side}: taken, **{res}**"


def _why_no_signal(a: str, b: str, rows: list, rules: dict, t: float) -> str:
    """Why the hour produced no counted trade, in plain words."""
    nt = [x for x in ((S.get("catchup") or {}).get("not_taken") or []) if a <= (x.get("time") or "") < b]
    if nt:
        whys = sorted({_short_why(x.get("why")) for x in nt})
        return f"Setups appeared but were not counted: **{'; '.join(whys)}**"
    if rows:
        return None  # the watched trades' own lines already say "watched only, not counted"
    ch = day_choppy(t, rules)
    if ch and ch["choppy"] and a >= ch["at"]:
        return "**Choppy day**: no counted trades after 10:30, and no setup formed to watch"
    return "**No setup formed**: no 5-min candle met all conditions of P1 (strong dip in a trend) or P3 (calm pullback)"


# hourly tiles after the first hour, to the close (NIFTY 10:30–11:30 … 14:30–15:30; Natural Gas 10:00–11:00 … 23:00–23:55)
HOURS = tuple(inst.hour_slots())
FH_END = inst.HOURS["first_hour_end"]                  # end of the first-hour tile (NIFTY 10:30)
OPEN_L = inst.label(inst.HOURS["open"])                # 9:15 (NIFTY) / 9:00 (Natural Gas)
FH_NAME = f"{OPEN_L}–{inst.label(FH_END)}"


KIND_WORD = {"green": "trended up", "red": "trended down", "neutral": "drifted (neutral)", "choppy": "choppy"}


def _rs(x: float) -> str:
    return f"₹{x:+,.0f}".replace("₹+", "+₹").replace("₹-", "−₹")


SETUP_NAME = {"trend_dip": "P1 trend dip", "calm_pullback": "P3 calm pullback", "trend_pullback": "A trend pullback",
              "sr_bounce": "S/R bounce at support", "sr_breakdown": "S/R support breakdown", "sr_reject": "S/R rejection at resistance",
              "sr_breakout": "S/R resistance breakout", "vwap_trend": "VWAP trend pullback",
              "orb_breakout": "B opening-range breakout", "strong_trend": "C strong-trend pullback"}


def _setup_name(sid: str | None) -> str:
    if not sid:
        return "a rules setup"
    base = re.sub(r"_(ce|pe|call|put)$", "", sid)
    return SETUP_NAME.get(base, base.replace("_", " "))


def _mins(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:5])


def _add_reviews(tl: dict | None, t: float, hours: list[dict], fh: dict | None) -> None:
    for r in (tl or {}).get("rows", []):
        try:
            r["review"] = trade_review(r, t, hours, fh)
        except Exception as e:  # noqa: BLE001 — a review must never break the page
            r["review"] = [f"(review unavailable: {type(e).__name__})"]


def _find_sig(r: dict, t: float) -> dict | None:
    """The signal behind a trade row: the live desk's, else the replay's (carried on the row)."""
    d0 = datetime.fromtimestamp(t, IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    t_in = d0 + _mins(r["in"]) * 60
    return min((x for x in S["desk"].signals if x.get("side") == r["side"]
                and abs((x.get("close_time") or x.get("created", 0)) - t_in) <= 360),
               key=lambda x: abs((x.get("close_time") or x.get("created", 0)) - t_in), default=None) or r.get("sig")


def trade_review(r: dict, t: float, hours: list[dict], fh: dict | None) -> list[str]:
    """User, 2026-12-09: 2–3 plain pointers per trade for the end-of-day review: why it was taken (or only watched),
    what the market and the premium pulse said at entry, and what happened, with a verdict: a normal loss inside
    the rules, or which warning signs were there. Display only."""
    side, word = r["side"], ("CALL" if r["side"] == "CE" else "PUT")
    d0 = datetime.fromtimestamp(t, IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    t_in = d0 + _mins(r["in"]) * 60
    sig = _find_sig(r, t)
    out = []
    # 1 · why
    bits = [f"**{_setup_name((sig or {}).get('setup'))}**"]
    st = (sig or {}).get("strength") or {}
    if st.get("total"):
        bits.append(f"indicators **{st.get(side, 0)} of {st['total']}** for {word}")
    pa = (sig or {}).get("price_action") or {}
    if pa.get("close_pos") is not None:
        cp = pa["close_pos"]  # already measured in the trade's direction (Engine.price_action)
        bits.append(f"entry candle {'strong' if cp >= 0.7 else 'weak'} ({cp:.0%})"
                    + (f", 1-min candles {'with' if pa['net_1m'] >= 0 else 'against'} it" if pa.get("net_1m") is not None else ""))
    if r["kind"] == "taken":
        out.append("🎯 Taken: all rules passed: " + ", ".join(bits) + ".")
        if (sig or {}).get("target_why"):
            out.append(f"📐 Stop −{sig.get('sl_pct') or 0:.0f}% · target +{sig.get('target_pct') or 0:.0f}%: {sig['target_why']}"
                       + (f" · lots: {sig['lots_why']}" if sig.get("lots_why") else "") + ".")
    elif r["kind"] == "watched":
        why = (sig or {}).get("watch_why") or r.get("why") or ""
        why = re.sub(r":.*", "", why).strip().lower() or "outside the counted rules"
        out.append(f"👁 Watched only (**{why}**), not counted: " + ", ".join(bits) + ".")
    else:
        out.append(f"⏸ Missed: the desk was not running; the rules would have taken it ({', '.join(bits)}).")
    # 2 · market at entry
    warn, good = [], []
    h = next((x for x in hours if x["from"] <= r["in"] < x["to"] and x["kind"] != "wait"), None)
    if h:
        hk, hname = h["kind"], f"{h['from']}–{h['to']}"
    elif fh and r["in"] < FH_END:
        e = fh.get("efficiency") or 0
        hk = ("green" if (fh.get("net") or 0) > 0 else "red") if e >= 0.35 else "neutral" if e >= 0.2 else "choppy"
        hname = FH_NAME
    else:
        hk, hname = None, ""
    with_side = {"CE": "green", "PE": "red"}[side]
    if hk:
        label = {"green": "trending up", "red": "trending down", "neutral": "neutral", "choppy": "choppy"}[hk]
        (good if hk == with_side else warn).append(f"{label} hour ({hname})")
    q = r.get("quality")
    if q == "STRONG":
        good.append("**STRONG** label")
    elif q == "WEAK":
        warn.append("**WEAK** label")
    ps = pulse.side_at(t_in, 5)
    if ps in ("ce", "pe"):
        (good if ps == side.lower() else warn).append(f"pulse at entry on the {'CALL' if ps == 'ce' else 'PUT'} side")
    elif ps:
        warn.append(f"pulse at entry {ps}")
    if (fh and fh.get("done") and "CHOPPY" in (fh.get("verdict") or "") and r["in"] >= FH_END
            and "CHOPPY" not in ((sig or {}).get("watch_why") or "").upper()):
        warn.append("choppy day")
    parts = ([("✔ " + ", ".join(good))] if good else []) + ([("⚠ " + ", ".join(warn))] if warn else [])
    out.append("📊 Market: " + (" · ".join(parts) if parts else "no hour verdict yet") + ".")
    # 3 · outcome + verdict
    if r["status"] != "closed":
        out.append("⏳ Still running.")
        return out
    dur = _mins(r["out"]) - _mins(r["in"]) if r.get("out") else None
    nm = r.get("nifty_move")
    mv = (f", NIFTY moved {abs(nm):.0f} pts {'with' if nm >= 0 else 'against'} the trade" if nm is not None else "")
    took = f" in {dur} min" if dur is not None else ""
    reason = (r.get("reason") or "").lower()
    if r["pnl_inr"] > 0 and "trailing" in reason:
        res = f"✅ Trailing stop locked in the profit{took}{mv}: the trend ran past the first chart level."
    elif r["pnl_inr"] > 0:
        res = f"✅ Target hit{took}{mv}."
        res += (" Won even with warning signs: a good result, but riskier than it looked." if len(warn) >= 2
                else " Everything lined up and it worked.")
    else:
        kind = "Stop hit" if "stop" in reason else "Closed at a loss" if "square" not in reason else "Squared off at the day's close-out time"
        res = f"❌ {kind}{took}{mv}."
        if not warn:
            res += " Everything said go: **a normal loss inside the rules, not a mistake.**"
        elif len(warn) == 1:
            res += f" One warning sign ({re.sub(r'[*]', '', warn[0])}); otherwise **a normal loss inside the rules.**"
        else:
            res += f" **Lesson:** {len(warn)} warning signs at entry; this mix loses more often."
    out.append(res)
    return out


def _live_spot(t: float) -> float | None:
    """The live NIFTY spot (refreshed every 2 s) while the market is open, so every 'so far' number matches the spot
    and the 'Today open' box at the top (user, 2026-12-10). None outside market hours / in practice runs."""
    if dry() or not is_market_open(t) or time.time() - (S.get("prices_at") or 0) > 30:
        return None
    return (S["chain"] or {}).get("spot")


def _so_far(c5: list[dict], t: float) -> tuple[float, float, float]:
    """(last, high, low) of the candles, the last price replaced by the live spot while the market is open."""
    last, hi, lo = c5[-1]["c"], max(x["h"] for x in c5), min(x["l"] for x in c5)
    sp = _live_spot(t)
    if sp:
        last, hi, lo = sp, max(hi, sp), min(lo, sp)
    return last, hi, lo


PULSE_WORD = {"ce": "CALL", "pe": "PUT", "stuck": "stuck", "mixed": "mixed", None: "…"}


def manage_line(p: dict, rules: dict) -> str:
    """One line on the open trade (user, 2026-12-10): what the in-trade rules see right now."""
    m, cfg = p.get("manage_now"), rules.get("manage", {})
    if not cfg.get("enabled", True) or not m:
        return ""
    pl = " / ".join(PULSE_WORD.get(m["pulse"].get(k)) for k in ("1", "5", "15"))
    tr = {"green": "trending up", "red": "trending down", "neutral": "neutral", "choppy": "choppy"}.get(m["trend"], "forming")
    if p.get("extended"):
        state = f"🎯 Target raised to +{cfg.get('extend_target_points', 30):.0f}"
    elif m["pulse_all_with"] and m["trend_with"]:
        state = "both with the trade"
    else:
        state = (f"target goes to +{cfg.get('extend_target_points', 30):.0f} when pulse 1/5/15 and the hour all agree; "
                 f"cut after {cfg.get('early_exit_after_min', 15):.0f} min if neither is with it and it never passed "
                 f"+{cfg.get('early_exit_max_gain', 10):.0f}")
    return f"In-trade check: pulse 1/5/15 min {pl} · hour {tr} → {state}"


def trend_now(t: float, rules: dict) -> str | None:
    """The current hour's trend for the in-trade rules (user, 2026-12-10): before 10:30 the 9:15–10:30 box so far
    (green / red / choppy); later the current hour's box, or the previous hour's final verdict while the current
    hour is still in its first 15 observing minutes."""
    hb = hour_boxes(t, rules, None)
    live = [h for h in hb if not h["done"]]
    if live and live[-1]["kind"] != "wait" and not live[-1].get("observing"):
        return live[-1]["kind"]
    done = [h for h in hb if h["done"]]
    if done:
        return done[-1]["kind"]
    fh = first_hour_box(t, rules)
    if fh and fh.get("efficiency") is not None:
        if not fh["done"] and not fh.get("live_verdict"):
            return None
        return ("green" if fh["net"] > 0 else "red") if fh["efficiency"] >= fh["need"] else "choppy"
    return None


def day_verdict(t: float, rules: dict, tl: dict | None, hours: list[dict], fh: dict | None) -> dict | None:
    """User, 2026-12-09: at 15:30 conclude the day: how was the day (trendy which side / neutral / choppy, same
    'how much of the swing NIFTY kept' rule on the whole 9:15–15:30 day), the story hour by hour, every trade
    (counted, watched, missed) and 2–3 pointers on what went right or wrong. Live 'so far' before 15:30."""
    day = ist_date(int(t))
    c5 = [x for x in (S["candles"].get("5m") or []) if ist_date(x["t"]) == day and x["t"] <= t]
    if len(c5) < 3:
        return None
    d0 = datetime.fromtimestamp(t, IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    final = t >= d0 + (inst.CLOSE[0] * 60 + inst.CLOSE[1]) * 60
    last, hi, lo = _so_far(c5, t) if not final else (c5[-1]["c"], max(x["h"] for x in c5), min(x["l"] for x in c5))
    net, rng = last - c5[0]["o"], hi - lo
    eff = abs(net) / rng if rng else 0.0
    kind = ("green" if net > 0 else "red") if eff >= 0.35 else "neutral" if eff >= 0.2 else "choppy"
    verdict = {"green": "📈 TRENDY DAY · GREEN (CALL side)", "red": "📉 TRENDY DAY · RED (PUT side)",
               "neutral": "⚪ NEUTRAL DAY", "choppy": "🌀 CHOPPY DAY"}[kind]
    reason = (f"NIFTY {'rose' if net > 0 else 'fell'} **{abs(net):.0f} pts** from the {OPEN_L} open"
              f"{' to the close' if final else ' so far'}, keeping **{eff:.0%}** of its **{rng:.0f}-pt** day range")
    # story: the tiles in order, equal neighbours merged
    parts = []
    if fh and fh.get("done"):
        fk = "choppy" if "CHOPPY" in (fh.get("verdict") or "") else ("green" if (fh.get("net") or 0) > 0 else "red")
        parts.append([inst.HOURS["open"], FH_END, fk])
    for h in hours:
        if h["kind"] == "wait":
            continue
        if parts and parts[-1][2] == h["kind"] and parts[-1][1] == h["from"]:
            parts[-1][1] = h["to"] if h["done"] else _hm(t)
        else:
            parts.append([h["from"], h["to"] if h["done"] else _hm(t), h["kind"]])
    story = [f"{a}–{b}: **{KIND_WORD[k]}**" for a, b, k in parts]
    counts = {k: sum(h["kind"] == k for h in hours) for k in ("green", "red", "neutral", "choppy")}
    rows = (tl or {}).get("rows", [])
    def grp(kd):
        rs = [r for r in rows if r["kind"] == kd]
        cl = [r for r in rs if r["status"] == "closed"]
        return {"n": len(rs), "won": sum(r["pnl_inr"] > 0 for r in cl), "lost": sum(r["pnl_inr"] <= 0 for r in cl),
                "open": len(rs) - len(cl), "pnl": sum(r["pnl_inr"] for r in rs),
                "net": sum(r.get("net_inr", r["pnl_inr"]) for r in rs)}
    tk, wa, mi = grp("taken"), grp("watched"), grp("missed")
    trades = []
    for label, g, word in (("Counted", tk, "taken"), ("Watched after 14:30", wa, "watched")):
        if g["n"]:
            trades.append(f"{label}: **{g['n']}** · won {g['won']} · lost {g['lost']}"
                          + (f" · open {g['open']}" if g["open"] else "") + f" · **{_rs(g['pnl'])}**"
                          + (f" (after charges {_rs(g['net'])})" if label == "Counted" else ""))
    if not tk["n"]:
        trades.insert(0, "Counted: **0** trades today")
    # pointers: what went right / wrong (user, 2026-12-10: in sync with the trade journal): one line per counted trade
    # built from the SAME review the journal shows (exit, market at entry, lesson), then one line on the day itself
    pts = []
    for r in [r for r in rows if r["kind"] == "taken"]:
        rv = r.get("review") or trade_review(r, t, hours, fh)
        side = "CALL" if r["side"] == "CE" else "PUT"
        rs_, out = str(r.get("reason") or ""), r.get("out")
        if r["status"] != "closed":
            icon, how = "⏳", f"still open ({_rs(r['pnl_inr'])} now)"
        else:
            icon = "✅" if r["pnl_inr"] > 0 else "❌"
            how = (f"target hit at {out}" + (" (target had been raised to +30)" if r.get("extended") else "")
                   if rs_.startswith("target") else
                   f"trailing stop hit at {out}" if rs_.startswith("trailing") else
                   f"stop hit at {out}" if rs_.startswith("stop") else
                   f"cut early at {out} by the in-trade rule (never above +10, pulse and trend not with it)"
                   if rs_.startswith("early exit") else
                   f"closed at {out} by the day's close-out" if "square-off" in rs_ else f"closed at {out} ({rs_})")
        market = re.sub(r"^\S+\s*Market:\s*", "", rv[1]).rstrip(".") if len(rv) > 1 else ""
        lesson = rv[2].split(". ", 1)[1] if len(rv) > 2 and ". " in rv[2] else ""
        pts.append(f"{icon} **{r['in']} {side}** {_rs(r['pnl_inr'])}: {how}. Market then: {market}."
                   + (f" {lesson}" if lesson else ""))
    trendy = [h for h in hours if h["kind"] in ("green", "red") and not h.get("observing")]
    if rules.get("choppy_day", {}).get("enabled") and fh and fh.get("done") and "CHOPPY" in (fh.get("verdict") or ""):
        pts.append("ℹ️ The 10:30 choppy-day rule stopped counted trades after 10:30.")
    if trendy and not any(r["kind"] == "taken" and any(h["from"] <= r["in"] < h["to"] for h in trendy) for r in rows):
        names = ", ".join(f"{h['from']}–{h['to'] if h['done'] else _hm(t)} ({'up' if h['kind'] == 'green' else 'down'})" for h in trendy)
        pts.append(f"⚠️ NIFTY **trended** in {names} but no setup passed all the rules then, so no trade was taken.")
    if not pts:
        pts.append("No trades and no strong trend: a quiet day; sitting out was in line with the rules.")
    return {"final": final, "at": _hm(t), "kind": kind, "verdict": verdict, "reason": reason, "net": round(net, 1),
            "range": round(rng, 1), "eff": round(eff, 2), "story": story, "hour_counts": counts, "trades": trades,
            "pointers": pts[:6], "counted": tk, "watched": wa, "missed": mi}


def hour_boxes(t: float, rules: dict, tl: dict | None) -> list[dict]:
    """User, 2026-12-09: after the 9:15–10:30 verdict, one small verdict per hour until 15:30 (14:30–15:30 added later):
    TRENDY GREEN / TRENDY RED (net move ≥ 35% of the hour's range, same as the choppy rule), NEUTRAL (20–35%),
    CHOPPY (< 20%), with the hour's 15-min candles as confirmation and the trades taken in that hour."""
    day = ist_date(int(t))
    d0 = datetime.fromtimestamp(t, IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    mins = lambda hhmm: int(hhmm[:2]) * 60 + int(hhmm[3:])  # noqa: E731
    out = []
    if not any(ist_date(x["t"]) == day for x in (S["candles"].get("5m") or [])):
        return out  # candles not loaded yet (e.g. just restarted)
    for a, b in HOURS:
        ta, tb = d0 + mins(a) * 60, d0 + mins(b) * 60
        if t < ta:
            break
        # appears the moment its hour starts and follows the forming candle live (user, 2026-12-09)
        c5 = [x for x in (S["candles"].get("5m") or []) if ta <= x["t"] < tb and x["t"] <= t and ist_date(x["t"]) == day]
        if not c5:
            out.append({"from": a, "to": b, "done": False, "kind": "wait", "verdict": "⏳ starting", "net": 0, "range": 0,
                        "eff": 0, "green5": 0, "n5": 0, "green15": 0, "n15": 0, "confirm": None, "trades": 0, "wins": 0,
                        "losses": 0, "pnl": 0, "watched": 0, "labels": []})
            continue
        c15 = [x for x in (S["candles"].get("15m") or []) if ta <= x["t"] < tb and x["t"] + 900 <= t]
        last, hi, lo = _so_far(c5, t) if t < tb else (c5[-1]["c"], max(x["h"] for x in c5), min(x["l"] for x in c5))
        net, rng = last - c5[0]["o"], hi - lo
        eff = abs(net) / rng if rng else 0.0
        kind = ("green" if net > 0 else "red") if eff >= 0.35 else "neutral" if eff >= 0.2 else "choppy"
        verdict = {"green": "📈 TRENDY · GREEN", "red": "📉 TRENDY · RED", "neutral": "⚪ NEUTRAL", "choppy": "🌀 CHOPPY"}[kind]
        g15 = sum(x["c"] > x["o"] for x in c15)
        conf = None
        if c15 and kind in ("green", "red"):
            agree = g15 if kind == "green" else len(c15) - g15
            conf = "15-min confirms" if agree * 2 > len(c15) else "15-min doesn't confirm"
        rows = [r for r in (tl or {}).get("rows", []) if r.get("in") and a <= r["in"] < b]
        taken = [r for r in rows if r["kind"] != "watched"]
        reason, why_no = _hour_reason(kind, net, rng), None
        # user, 2026-12-10: watch the first 15 minutes of each hour, then a running "so far" verdict, final at the hour's end
        observing = t < ta + 900
        if not taken:
            why_no = _why_no_signal(a, b, rows, rules, t)
        out.append({"reason": reason, "why_no": why_no, "trade_lines": [_trade_line(r) for r in rows],
                    "from": a, "to": b, "done": t >= tb, "kind": kind, "observing": observing,
                    "upto": _hm(min(t, tb)), "observe_until": _hm(ta + 900), "verdict": verdict, "net": round(net, 1),
                    "range": round(rng, 1), "eff": round(eff, 2), "green5": sum(x["c"] > x["o"] for x in c5), "n5": len(c5),
                    "green15": g15, "n15": len(c15), "confirm": conf,
                    "trades": len(taken), "wins": sum((r.get("pnl_inr") or 0) > 0 and r.get("status") == "closed" for r in taken),
                    "losses": sum((r.get("pnl_inr") or 0) <= 0 and r.get("status") == "closed" for r in taken),
                    "pnl": sum(r.get("pnl_inr") or 0 for r in taken), "watched": len(rows) - len(taken),
                    "labels": [r.get("quality") for r in taken if r.get("quality")]})
    return out


def line_15m(t: float, rules: dict) -> str:
    """User's experience: look at the 15-min chart too. Shown for context only (60-day test: as a filter it didn't help)."""
    c15 = [b for b in (S["candles"].get("15m") or []) if b["t"] + 900 <= t]
    if len(c15) < 30:
        return ""
    s15 = Series(c15, rules)
    st, e9, i = s15.get("supertrend_dir")[-1], s15.get("ema_9")[-1], len(c15) - 1
    b = c15[-1]
    return (f"15-min chart: Supertrend {'↑ up' if st == 1 else '↓ down' if st == -1 else '—'} · close {b['c']:.0f} "
            f"{'above' if e9 and b['c'] > e9 else 'below'} EMA 9 · last 15-min candle {'green' if b['c'] > b['o'] else 'red'}")


def opening_box(t: float, rules: dict) -> dict | None:
    """User, 2026-12-09: the 9:15–9:30 result in its OWN box (frozen at 9:30), apart from the live trend after it."""
    day = ist_date(int(t))
    first = [b for b in S["candles"].get("5m", []) if ist_date(b["t"]) == day][:3]
    if not first:
        return None
    done = len(first) == 3 and first[-1]["t"] + 300 <= t
    o, c = first[0]["o"], first[-1]["c"]
    hi, lo = max(b["h"] for b in first), min(b["l"] for b in first)
    b = ((S["snapshot"] or {}).get("strength") or {}).get("bias")
    side = (b or {}).get("side")
    return {"done": done, "open": o, "close": c, "high": hi, "low": lo, "move": round(c - o, 1), "range": round(hi - lo, 1),
            "side": side if done and b else None, "ce": (b or {}).get("ce"), "pe": (b or {}).get("pe"), "total": (b or {}).get("total"),
            "verdict": (None if not (done and b) else {"CE": "🟢 GREEN · CALL side", "PE": "🔴 RED · PUT side"}.get(side, "⚪ NEUTRAL · no clear side"))}


def _bias_line() -> str:
    b = ((S["snapshot"] or {}).get("strength") or {}).get("bias")
    if not b:
        return "Day bias: not decided yet (needs the 9:30 candle)."
    tag = {"CE": "🟢 GREEN, CALL side", "PE": "🔴 RED, PUT side"}.get(b["side"], "⚪ NEUTRAL, no clear side")
    return f"Day bias at {b['at']}: {tag} (CALL {b['ce']}/{b['total']} · PUT {b['pe']}/{b['total']}). Shown for context; setups can still fire either side."


# ── state & charts ───────────────────────────────────────────────────────────
def day_info(t: float, rules: dict) -> dict:
    """The trading date shown on top, and whether it's NIFTY expiry day (Groww's chain expiry, else the weekly weekday)."""
    d = datetime.fromtimestamp(t, IST).date()
    exp = (S["chain"] or {}).get("expiry")
    if exp:
        expiry_day = str(d) == str(exp)
    else:
        expiry_day = d.weekday() == rules.get("option", {}).get("expiry_weekday", 1)
    return {"date": str(d), "label": f"{d:%a}, {d.day} {d:%b %Y}", "expiry_day": expiry_day, "expiry": str(exp) if exp else None}


def day_levels(t: float) -> dict | None:
    """User, 2026-12-10: under the spot price: yesterday's high / close / low and today's open (Groww 5-min index
    candles; close = last candle's close, which can differ by a few points from NSE's official 30-min-average close)."""
    day = ist_date(int(t))
    c5 = [b for b in (S["candles"].get("5m") or []) if b["t"] <= t]
    prev = [b for b in c5 if ist_date(b["t"]) < day]
    if not prev:
        return None
    pd = ist_date(prev[-1]["t"])
    pb = [b for b in prev if ist_date(b["t"]) == pd]
    tb = [b for b in c5 if ist_date(b["t"]) == day]
    # user, 2026-12-11: the day range 9:15–9:35 (orb_minutes): high = resistance, low = support for the S/R setups
    orm = int(load("rules.yaml").get("orb_minutes", 20))
    orb = [b for b in tb if b["t"] < tb[0]["t"] + orm * 60] if tb else []
    done = bool(tb) and t >= tb[0]["t"] + orm * 60
    return {"prev_day": f"{pd:%a} {pd.day} {pd:%b}", "prev_high": max(b["h"] for b in pb), "prev_low": min(b["l"] for b in pb),
            "prev_close": pb[-1]["c"], "today_open": tb[0]["o"] if tb else None,
            "range_high": max(b["h"] for b in orb) if orb else None, "range_low": min(b["l"] for b in orb) if orb else None,
            "range_done": done, "range_label": f"{inst.label(_hm(tb[0]['t']))}–{inst.label(_hm(tb[0]['t'] + orm * 60))}" if tb else ""}


# ── Live trading page (user, 2026-12-11): each user's own Groww Trade API key, TOTP secret, registered IP, ON/OFF ──
# ── broker drop-down (user, 2026-12-14): Groww (default) or Dhan, per desk ───────────────────────────────────────
def broker_locked() -> str | None:
    """Why the broker can't be changed right now (None = it can)."""
    if lt.switch().get("on"):
        return f"Live is ON with {lt.BN()}: switch Live OFF before changing the broker."
    if any(p["status"] == "open" and (p.get("live") or {}).get("state") in ("entry_sent", "filled", "protected", "exit_sent")
           for p in S["desk"].positions):
        return f"A live trade is open on {lt.BN()}: change the broker after it is closed."
    return None


def switch_broker(b: str) -> str:
    if b not in broker.BROKERS:
        raise ValueError("Unknown broker.")
    if b == broker.current():
        return f"{broker.label(b)} is already this desk's broker."
    lock = broker_locked()
    if lock:
        raise ValueError(lock)
    broker.set_broker(b)
    lt.STATE.update(account=None, ip_checked=0, ip_ok=None)
    if not dry():   # a practice day keeps its scripted data; the new broker's feed takes over when it ends
        S.update(provider=real_feed(), status="", candles_at=0, chain_at=0)
    journal("broker", broker=b)
    return (f"Broker set to {broker.label(b)}: market data now comes from {broker.label(b)}"
            + ", and with Live ON real orders go there. Do the checklist below for it.")


@app.get("/api/broker")
def api_broker_get():
    return {"broker": broker.current(), "label": broker.label(), "options": broker.options(), "locked": broker_locked(),
            "auth": auth_status()}


@app.post("/api/broker")
def api_broker_post(body: dict = Body(...)):
    try:
        msg = switch_broker(str(body.get("broker", "")))
    except ValueError as ex:
        raise HTTPException(409, str(ex)) from None
    return {"ok": True, "msg": msg, "broker": broker.current(), "label": broker.label()}


def _live_steps() -> tuple[list, dict]:
    """User, 2026-12-11: every condition for a live order, as (state done/todo/bad, title, detail, action html)."""
    from html import escape as e
    v, c = lt.view(S["desk"]), lt.creds()
    bn, dh = lt.BN(), lt.is_dhan()
    ip_now, on, acc, conf = v["ip_now"] or "", v["on"], v.get("account") or {}, v.get("ip_confirmed")
    fetched = bool(acc.get("segments") is not None and not (acc.get("error") and not acc.get("segments")))
    when = (f'{datetime.fromtimestamp(acc["t"], IST):%d %b %H:%M}' if acc.get("t") else "")
    form = lambda action, button, cls="", extra="": (  # noqa: E731
        f'<form method="post" action="/live"><input type="hidden" name="action" value="{action}">{extra}'
        f'<button class="{cls}">{button}</button></form>')
    keys_form = ('<form method="post" action="/live" autocomplete="off"><input type="hidden" name="action" value="save">'
                 f'<input type="password" name="api_key" placeholder="{"TOTP token (API key): saved ✓" if c.get("api_key") else "TOTP token (API key)"}" autocomplete="off">'
                 f'<input type="password" name="totp_secret" placeholder="{"TOTP secret: saved ✓" if c.get("totp_secret") else "TOTP secret (text under the QR code)"}" autocomplete="off">'
                 '<button>Save</button></form>')
    steps = []   # (state: done / todo / bad, title, what's true or what to do, action html)
    if dh:   # user, 2026-12-14: Dhan login = Client ID + 24-h access token (renewed by the desk) or PIN + TOTP secret
        ds = dhan.status()
        keys_form = ('<form method="post" action="/live" autocomplete="off"><input type="hidden" name="action" value="dhan_save">'
                     f'<input type="text" name="client_id" placeholder="{"Dhan Client ID: saved ✓" if c.get("client_id") else "Dhan Client ID"}" autocomplete="off">'
                     f'<input type="password" name="access_token" placeholder="{"Access token: saved ✓" if c.get("access_token") else "Access token (web.dhan.co, valid 24 h)"}" autocomplete="off">'
                     '<details><summary>Automatic daily login (optional): PIN + TOTP secret</summary>'
                     f'<input type="password" name="pin" placeholder="{"Dhan PIN: saved ✓" if c.get("pin") else "Dhan PIN"}" autocomplete="off">'
                     f'<input type="password" name="totp_secret" placeholder="{"TOTP secret: saved ✓" if c.get("totp_secret") else "TOTP secret (Dhan Web → Setup TOTP)"}" autocomplete="off">'
                     '</details><button>Save</button></form>')
        exp = (f" Token valid until {datetime.fromtimestamp(ds['token_exp'], IST):%d %b %H:%M}." if ds.get("token_valid") else
               " The access token has expired: paste a new one." if ds.get("token") and not ds.get("auto_login") else "")
        steps.append(("done" if (ds["token_valid"] or ds["auto_login"]) else "bad", "Dhan login saved",
                      "Client ID and access token are stored on this computer only."
                      + (" PIN + TOTP saved: the desk makes a new token by itself each day." if ds["auto_login"] else
                         " The desk renews the token while it is still valid; once it has expired, paste a new one.") + exp,
                      f'<details{"" if ds["token_valid"] or ds["auto_login"] else " open"}><summary>Change login</summary>{keys_form}</details>')
                     if v["configured"] else
                     ("todo", "Save your Dhan login",
                      "On web.dhan.co → Profile → Trading &amp; Data APIs → Generate Access Token: copy your Client ID and the "
                      "access token (valid 24 h). Market data needs Dhan's Data API plan (₹499/month).", keys_form))
    else:
        steps.append(("done", f"{bn} Trade API key saved", "TOTP token and secret are stored on this computer only.",
                      f'<details><summary>Change keys</summary>{keys_form}</details>') if v["configured"] else
                     ("todo", f"Save your {bn} Trade API key",
                      "On groww.in → Trading APIs → Generate TOTP token: copy the TOTP token and the TOTP secret (text under the QR code).",
                      keys_form))
    if not v["configured"]:
        steps.append(("todo", f"Test the login to {bn}", "Do step 1 first.", ""))
    elif fetched:
        steps.append(("done", f"Login to {bn} works", f"Checked {when}.", form("test", "Test again", "alt2 small")))
    else:
        steps.append(("bad" if acc.get("error") else "todo", f"Test the login to {bn}",
                      (f"{bn} said: {e(acc['error'])}" if acc.get("error") else "Click Test connection. It only reads your account; no order is sent."),
                      form("test", "Test connection")))
    need = acc.get("need") or f"{lt.SEG_NAME.get(lt.SEG, lt.SEG)} on {lt.EXCH}"
    if fetched and acc.get("ok"):
        steps.append(("done", f"{e(need)} enabled on your {bn} account", f"Your segments: {e(', '.join(acc.get('segments') or []))}.", ""))
    elif fetched:
        steps.append(("bad", f"Enable {e(need)} on your {bn} account",
                      f"Missing: {e(' and '.join(acc.get('missing') or []))}. Enable it in the {bn} app (Profile → Segments), then click Test again.",
                      form("test", "Test again")))
    else:
        steps.append(("todo", f"{e(need)} enabled on your {bn} account", "Checked automatically by step 2.", ""))
    # user, 2026-12-11: money on the Groww account, fetched fresh on every Test / Live ON (and every 30 min while Live)
    bal, minb = acc.get("balance"), lt.MIN_BALANCE
    sug = lt.SUGGEST.get(inst.KEY, "₹10,000 or more")
    if not fetched:
        steps.append(("todo", f"At least ₹{minb:,} on your {bn} account", f"Checked by step 2 (Test connection). Suggested for "
                      f"{e(inst.NAME)}: <b>{sug}</b>.", ""))
    elif "balance" not in acc:   # checked before this step existed
        steps.append(("todo", f"At least ₹{minb:,} on your {bn} account", f"Not read yet. Click Test again to fetch your balance "
                      f"(suggested for {e(inst.NAME)}: <b>{sug}</b>).", form("test", "Test again")))
    elif bal is None:
        steps.append(("bad", f"Read your {bn} balance", f"Couldn't read the balance{': ' + e(acc['balance_error']) if acc.get('balance_error') else ''}. "
                      "Click Test again.", form("test", "Test again")))
    elif bal < minb:
        steps.append(("bad", f"Add money on {bn}: balance ₹{bal:,.0f}",
                      f"You can't place live trades with less than <b>₹{minb:,}</b>: there's no position worth taking for the day. "
                      f"Add money on {bn} (suggested for {e(inst.NAME)}: <b>{sug}</b>), then click Test again. "
                      f"<small>({e(acc.get('balance_kind') or '')}, checked {when})</small>", form("test", "Test again")))
    else:
        steps.append(("done", f"{bn} balance ₹{bal:,.0f}",
                      f"Enough for live trades (minimum ₹{minb:,}; suggested for {e(inst.NAME)}: {sug}). "
                      f"<small>{e(acc.get('balance_kind') or '')}, checked {when}</small>", form("test", "Refresh", "alt2 small")))
    if conf and conf == ip_now:
        steps.append(("done", f"Static IP registered on {bn}", f"You confirmed <b>{e(ip_now)}</b>. If your internet IP changes, this step turns pending again.", ""))
    else:
        steps.append(("bad" if conf else "todo", f"Register your static IP on {bn}",
                      (f"Your IP changed from {e(conf)}. " if conf else "")
                      + f'Your internet IP now: <b class="big">{e(ip_now or "checking…")}</b><br>'
                      + ("On web.dhan.co → Profile → Trading &amp; Data APIs → Static IP, add exactly this IP (Dhan locks it for 7 days), "
                         if dh else "On groww.in → Trading APIs → static IP, add exactly ")
                      + f"{'' if dh else 'this IP, '}then confirm here. {bn} rejects every order from an unregistered IP (Test connection can't see this).",
                      form("ip", f"I have registered {e(ip_now)} on {bn}") if ip_now else ""))
    # user, 2026-12-11: more conditions: Groww data login (signals), Stop trading not pressed, market open right now
    dok, dwhy = dhan.ready() if dh else (bool(oauth.access_token()), "")
    if dok:
        steps.append(("done", f"{bn} data connected", f"Prices, candles and the option chain come from {bn}, so signals can form."
                      + (" (Dhan's Data API plan is needed for this.)" if dh else ""), ""))
    elif dh:
        steps.append(("bad", "Connect Dhan data", f"{e(dwhy)}. Without it no signals can form.", ""))
    else:
        steps.append(("bad", f"Connect {bn} data", f"The desk has no {bn} data login, so no signals can form. Click "
                      f"<b>Authorize with {bn}</b> on the desk's main page.", f'<a class="btn" href="/?i={inst.KEY}">Open the desk</a>'))
    if effective_guard().get("kill_switch"):
        steps.append(("bad", "“Stop trading today” is pressed", "No new trades today. Click <b>Start trading again</b> on the desk "
                      "if you want trades.", f'<a class="btn" href="/?i={inst.KEY}">Open the desk</a>'))
    else:
        steps.append(("done", "Trading not stopped", "“Stop trading today” is not pressed.", ""))
    ses = inst.session(now())
    last = inst.label(inst.HOURS["last_entry"])
    if ses["open"]:
        steps.append(("done", f"{e(ses['exchange'])} market open now",
                      f"{e(ses['status'])}. The desk takes new entries until {last}.", ""))
    else:
        steps.append(("todo", f"{e(ses['exchange'])} market is closed",
                      f"{e(ses['status'])} (hours {e(ses['hours'])}). Nothing can be traded now: switch Live on once the market is open.", ""))
    return steps, v


def _live_page(msg: str = "", err: str = "") -> HTMLResponse:
    """User, 2026-12-11: the Live page as a clear checklist: what's done ✓, what's still pending ⚠ (with the one action for
    it), and the Live switch only once every check passes. Details and alerts are folded away."""
    from html import escape as e
    steps, v = _live_steps()
    on = v["on"]
    bn = lt.BN()
    form = lambda action, button, cls="", extra="": (  # noqa: E731
        f'<form method="post" action="/live"><input type="hidden" name="action" value="{action}">{extra}'
        f'<button class="{cls}">{button}</button></form>')
    done = sum(st == "done" for st, *_ in steps)
    ready = done == len(steps)
    icon = {"done": "✓", "todo": "!", "bad": "✕"}
    rows = "".join(f'<div class="step {st}"><div class="ic">{icon[st]}</div><div class="tx"><b>{i}. {t}</b><span>{d}</span>{act}</div></div>'
                   for i, (st, t, d, act) in enumerate(steps, 1))
    if on:
        top = (f'<div class="banner live">🔴 LIVE is ON for {e(inst.NAME)}: counted rule trades place real {bn} orders.</div>'
               + ("" if ready else '<div class="banner warn">⚠ Not passing: step '
                  + ", ".join(str(i) for i, (st, *_) in enumerate(steps, 1) if st != "done")
                  + '. No new live orders until every check is ✓ (open live trades are still managed).</div>'))
        switch = form("off", "Switch live OFF (paper only)", "alt2")
    elif ready:
        top = f'<div class="banner ok">✓ All {len(steps)} checks done. Live is OFF: switch it on when you are ready.</div>'
        switch = form("on", "Switch LIVE ON", "red", "") .replace(
            "<form ", f"<form onsubmit=\"return confirm('Switch LIVE trading ON? Every counted rule trade will place a REAL order on your {bn} account, automatically.')\" ", 1)
    else:
        pend = ", ".join(str(i) for i, (st, *_) in enumerate(steps, 1) if st != "done")
        top = (f'<div class="banner warn">⚠ {done} of {len(steps)} checks done. Live orders can\'t be placed until every check is ✓ '
               f'(pending: step {pend}).</div>')
        switch = '<button class="red" disabled>Switch LIVE ON</button>'
    if v.get("off_why"):
        top = f'<div class="banner bad">⛔ Live was switched OFF automatically: {e(v["off_why"])}.</div>' + top
    alerts = "".join(f'<div class="al {a["level"]}">{datetime.fromtimestamp(a["t"], IST):%H:%M} · {e(a["msg"])}</div>' for a in reversed(v["alerts"]))
    sq = inst.label(inst.HOURS["square_off"])
    how = ("<details><summary>How live trading works</summary><p>When Live is ON, every trade the desk counts by your rules "
           f"(entries until {inst.label(inst.HOURS['last_entry'])}, one at a time) is also sent to {bn}: market BUY, 1 lot, then a "
           f"target/stop-loss order held at {bn}. The desk's own exits (early exit, {sq} square-off) sell it. Watched trades "
           "stay paper. Stop trading, Live OFF, a changed IP or a missing segment stop NEW live trades; exits always go out."
           + ("" if inst.IS_NIFTY else f" This {e(inst.NAME)} desk has its own Live switch (the {bn} key is shared with your other "
              f"desks). Its rules were only tested on Nifty and its live orders have never been tried on {bn}.")
           + "</p></details>")
    lock = broker_locked()
    opts = "".join(f'<option value="{o["key"]}"{" selected" if o["key"] == broker.current() else ""}>{o["label"]}</option>'
                   for o in broker.options())
    pick = ('<form method="post" action="/live" class="brk"><input type="hidden" name="action" value="broker">'
            f'<label>Broker <select name="broker" onchange="this.form.submit()"{" disabled" if lock else ""}>{opts}</select></label>'
            + (f'<small>{e(lock)}</small>' if lock else
               '<small>Market data and (with Live ON) real orders come from this broker. Each broker has its own login, '
               'IP confirmation and balance check below.</small>') + '<noscript><button>Use this broker</button></noscript></form>')
    body = (f'<h1>Live trading · {e(inst.NAME)}</h1>' + pick
            + (f'<div class="flash ok">{e(msg)}</div>' if msg else "") + (f'<div class="flash err">{e(err)}</div>' if err else "")
            + top + f'<div class="steps">{rows}</div>' + switch + how
            + (f'<details><summary>Recent live alerts ({len(v["alerts"])})</summary>{alerts}</details>' if alerts else "")
            + f'<a class="btn alt" href="/?i={inst.KEY}">Back to the desk</a>')   # ?i=: the gateway's bare "/" is the home page
    extra = ("<style>.box{width:min(560px,94vw)}.banner{border-radius:12px;padding:10px 12px;font-weight:600;font-size:14px;margin:10px 0}"
             ".banner.live{background:#ff453a;color:#fff}.banner.ok{background:rgba(48,209,88,.15);color:#30d158}"
             ".banner.warn{background:rgba(255,159,10,.14);color:#ffb340}.banner.bad{background:rgba(255,69,58,.15);color:#ff6961}"
             ".flash{font-size:14px;margin:6px 0}.flash.ok{color:#30d158}.flash.err{color:#ff453a}"
             ".steps{margin:8px 0 4px}.step{display:flex;gap:12px;padding:12px 0;border-top:1px solid #2c2c2e}"
             ".step .ic{flex:0 0 26px;height:26px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-size:14px}"
             ".step.done .ic{background:#30d158;color:#000}.step.todo .ic{background:#ff9f0a;color:#000}.step.bad .ic{background:#ff453a;color:#fff}"
             ".step .tx{flex:1;min-width:0}.step .tx b{display:block;font-size:15px}.step .tx span{display:block;color:#98989f;font-size:13px;margin-top:2px}"
             ".step.done .tx b{color:#d1d1d6}.step .big{color:#f5f5f7;font-size:17px}"
             ".step button{margin-top:8px;padding:9px}.step button.small{display:inline-block;width:auto;padding:5px 12px;font-size:13px}"
             "button.red{background:#ff453a}button.alt2{background:#3a3a3c}button:disabled{opacity:.35;cursor:not-allowed}"
             "details{margin-top:12px;font-size:14px;color:#98989f}summary{cursor:pointer;color:#0a84ff}"
             ".al{font-size:13px;padding:6px 0;border-bottom:1px solid #333}.al.error{color:#ff6961}.al.warn{color:#ffb340}"
             ".brk{margin:6px 0 10px}.brk label{font-weight:600;font-size:15px}.brk select{margin-left:8px;padding:6px 10px;"
             "border-radius:8px;background:#2c2c2e;color:#f5f5f7;border:1px solid #3a3a3c;font-size:15px}"
             ".brk small{display:block;color:#98989f;font-size:12px;margin-top:4px}</style>")
    return HTMLResponse(server_mode.PAGE.format(title="Live trading", body=extra + body), 400 if err else 200)


@app.get("/live", response_class=HTMLResponse)
async def live_get():
    await lt.check_ip(force=True)
    return _live_page()


@app.post("/live", response_class=HTMLResponse)
async def live_post(request: Request):
    f = await server_mode.form(request)
    act = f.get("action")
    bn = lt.BN()
    if act == "broker":
        try:
            msg = switch_broker(str(f.get("broker", "")))
        except ValueError as ex:
            return _live_page(err=str(ex))
        await lt.check_ip(force=True)
        return _live_page(msg=msg)
    if act == "dhan_save":
        if not lt.is_dhan():
            return _live_page(err="Pick Dhan as the broker first.")
        sec = str(f.get("totp_secret", "")).replace(" ", "").strip().upper()
        if sec:
            try:
                lt.totp(sec)
            except Exception:  # noqa: BLE001
                return _live_page(err="That TOTP secret isn't valid (the letters-and-digits text shown when you set up TOTP on Dhan Web). Nothing saved.")
        pin = str(f.get("pin", "")).strip()
        if pin and not pin.isdigit():
            return _live_page(err="The Dhan PIN is digits only. Nothing saved.")
        ip = lt.creds().get("ip") or (await lt.check_ip(force=True)) or ""
        dhan.save_creds(str(f.get("client_id", "")), str(f.get("access_token", "")), pin, sec, ip)
        if not lt.configured():
            return _live_page(err="The Dhan Client ID and an access token (or PIN + TOTP secret) are needed.")
        lt.STATE.pop("account", None)
        await lt.check_ip(force=True)
        return _live_page(msg="Dhan login saved. Next: Test connection (step 2).")
    if act == "save" and lt.is_dhan():
        return _live_page(err="These are Groww's keys; this desk's broker is Dhan. Use the Dhan login form.")
    if act == "save":
        ip = str(f.get("ip", "")).strip() or lt.creds().get("ip") or (await lt.check_ip(force=True)) or ""
        sec = str(f.get("totp_secret", "")).replace(" ", "").strip().upper()
        if sec:
            try:
                lt.totp(sec)
            except Exception:  # noqa: BLE001
                return _live_page(err="That TOTP secret isn't valid (it's the letters-and-digits text shown under the QR code). Nothing saved.")
        lt.save_creds(str(f.get("api_key", "")), sec, ip)
        if not lt.configured():
            return _live_page(err="Both the TOTP token and the TOTP secret are needed.")
        await lt.check_ip(force=True)
        return _live_page(msg="Keys saved. Next: Test connection (step 2).")
    if act == "test":
        try:
            await lt.token(force=True)
            a = await lt.account_check(force=True)
            if a.get("error"):
                raise lt.LiveError(a["error"])
            seg = ", ".join(a.get("segments") or [])
            bal = a.get("balance")
            return _live_page(msg=f"Login to {bn} works ✓" + (f" · segments: {seg}" if seg else "")
                              + (f" · balance ₹{bal:,.0f}" if bal is not None else " · balance couldn't be read"))
        except Exception as e:  # noqa: BLE001
            return _live_page(err=f"{bn} said: {e}")
    if act == "on":
        if not lt.configured():
            return _live_page(err=f"Save your {bn} Trade API details first.")
        ip = await lt.check_ip(force=True)
        a = await lt.account_check(force=True)
        if a.get("ok") is False:
            return _live_page(err=f"Your {bn} account does not have {' and '.join(a['missing'])} enabled. Enable it in the {bn} app first.")
        if not a.get("balance_ok"):
            bal = a.get("balance")
            return _live_page(err=f"Your {bn} balance is {'unknown' if bal is None else f'₹{bal:,.0f}'}: at least ₹{lt.MIN_BALANCE:,} is "
                                  f"needed for live trading. Add money on {bn} (suggested for {inst.NAME}: "
                                  f"{lt.SUGGEST.get(inst.KEY, '₹10,000 or more')}), then try again.")
        if not ip or lt.ip_confirmed() != ip:
            return _live_page(err=f"Confirm your static IP first (step 5). {bn} rejects every order from an unregistered IP.")
        pend = [f"{i}. {re.sub('<[^>]+>', '', t)}" for i, (st, t, *_) in enumerate(_live_steps()[0], 1) if st != "done"]
        if pend:
            return _live_page(err="Live can't be switched on yet. Not done: " + " · ".join(pend))
        lt.set_switch(True)
        return _live_page(msg=f"LIVE is ON for {inst.NAME}, with {ip} confirmed as registered on {bn}.")
    if act == "off":
        lt.set_switch(False)
        return _live_page(msg="Live is OFF: new trades are paper only.")
    if act == "ip":
        ip = await lt.check_ip(force=True)
        c = lt.creds()
        if not ip:
            return _live_page(err="Couldn't read your internet IP right now.")
        lt.confirm_ip(ip)
        await lt.check_ip(force=True)
        return _live_page(msg=f"Confirmed: {ip} is registered on your {bn} account.")
    return _live_page(err="Unknown action.")


@app.get("/api/brief")
def api_brief():
    """User, 2026-12-11: one line per instrument for the tabs on top of every page (gateway /api/overview)."""
    t = now()
    desk: Desk = S["desk"]
    lv = day_levels(t) or {}
    spot = (S["chain"] or {}).get("spot") or ((S["candles"]["5m"] or [{}])[-1].get("c"))
    pc = lv.get("prev_close")
    op = next((p for p in desk.positions if p["status"] == "open" and not p.get("observed")), None)
    counted = [p for p in desk.today_positions(t) if not p.get("observed")]
    sig = next((x for x in desk.signals if x.get("created", 0) > t - 900), None)
    sd = S.get("spot_day") or {}
    if sd.get("pct") is not None and time.time() - sd.get("t", 0) < 120:  # Groww's own day change (MCX runs past 15:30)
        chg, pct = sd.get("chg"), sd["pct"]
    else:
        chg, pct = (round(spot - pc, 2), round(100 * (spot - pc) / pc, 2)) if spot and pc else (None, None)
    return {**inst.info(), "spot": spot, "chg": chg, "chg_pct": round(pct, 2) if pct is not None else None,
            "authorized": bool(auth_status()["authorized"]), "broker": broker.current(), "broker_label": broker.label(),
            "error": S["error"], "market_open": is_market_open(t),
            "session": inst.session(t),
            "account_warn": (lambda a: f"{lt.BN()} account: {' and '.join(a['missing'])} not enabled, live orders blocked"
                             if a and a.get("ok") is False else
                             f"{lt.BN()} balance ₹{a['balance']:,.0f} (below ₹{lt.MIN_BALANCE:,}): live orders blocked"
                             if a and lt.switch().get("on") and a.get("balance") is not None and not a.get("balance_ok") else None
                             )(lt.account_view() if lt.configured() else None),
            "live_on": bool(lt.switch().get("on", False) and lt.configured()),
            "kill": bool(effective_guard().get("kill_switch")),
            "open": {"side": op["side"], "contract": op["contract"], "pnl_pts": op.get("pnl_pts"), "pnl_inr": op.get("pnl_inr"),
                     "live": bool((op.get("live") or {}).get("fill"))} if op else None,
            "trades": len(counted), "pnl_inr": round(sum(p.get("pnl_inr") or 0 for p in counted)),
            "signal": {"side": sig.get("side"), "status": sig.get("status"), "setup": sig.get("setup")} if sig else None,
            "updated": S["last_update"]}


@app.get("/api/settings")
def api_settings():
    """⚙ Settings pop-up (user, 2026-12-13): lot size, target, stop from config/rules.yaml + what a new trade gets now."""
    t = now()
    cfg = settings_mod.read(CFG / "rules.yaml")
    guard = effective_guard()
    op = next((p for p in S["desk"].positions if p["status"] == "open" and p.get("kind") == "paper"), None)
    sig = next((x for x in S["desk"].signals if op and x.get("id") == op["id"]), None) if op else None
    ch_ = S["chain"] or {}
    lot = ch_.get("lot_size") or guard.get("lot_size", 65)
    atm = next((r for r in ch_.get("rows", []) if r["strike"] == ch_.get("atm")), None)
    sample = ((atm or {}).get("CE") or {}).get("ltp") or 150
    return {**cfg, "instrument": inst.NAME, "shared": "one rules.yaml for every desk (all instruments)",
            "lot_size": lot, "sample_premium": sample, "live_on": bool(lt.switch().get("on", False) and lt.configured()),
            "broker_label": lt.BN(),
            "max_lots_guard": guard.get("max_lots_per_trade", 2),
            "capital_now": exits_mod.lots_for(sample, lot, {"mode": "capital"}, guard, lt.account_file()),
            "today": settings_mod.today(S["candles"]["5m"], _live_spot(t), cfg,
                                        dict(op, target_why=(sig or {}).get("target_why")) if op else None)}


@app.post("/api/settings")
def api_settings_save(body: dict = Body(...)):
    try:
        cfg = settings_mod.save(CFG / "rules.yaml", body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    S["desk"]._j("settings", **cfg)
    return {"ok": True, **cfg, "note": "Saved to config/rules.yaml. Used from the next trade; an open trade keeps its stop and target."}


@app.get("/api/state")
def api_state():
    guard, rules = effective_guard(), load("rules.yaml")
    t = now()
    c5 = S["candles"]["5m"]
    desk: Desk = S["desk"]
    cv = S["chain_view"]
    rows = []
    if S["chain"] and cv:
        atm = cv["summary"]["atm"]
        rows = [r for r in S["chain"]["rows"] if abs(r["strike"] - atm) <= max(300 * inst.SCALE, 3 * inst.I["strike_step"])]
    p = S["provider"]
    m = S["mock"]
    return {
        "now": t, "feed": p.name, "dry_run": dry(), "day": day_info(t, rules), "instrument": inst.info(), "session": inst.session(t),
        "dry": {"scenario": m.scenario, "speed": m.clock.speed, "support": m.support,
                "resistance": m.resistance, "paused": m.clock.frozen is not None} if dry() else None,
        "market_open": is_market_open(t), "levels": day_levels(t),
        "auth": auth_status(), "broker": {"key": broker.current(), "label": broker.label(), "options": broker.options()},
        "status": S["status"], "error": S["error"], "last_update": S["last_update"],
        "spot": (S["chain"] or {}).get("spot") or (c5[-1]["c"] if c5 else None),
        "strength_cfg": rules.get("strength", {}), "rules_name": rules.get("name"), "rules_errors": S["rules_errors"],
        "snapshot": S["snapshot"], "last_eval_bar": S["last_eval_bar"],
        "chain_view": cv, "chain_rows": rows,
        "guardrails": guard,
        "live": lt.view(desk),
        "signals": desk.signals[:30], "positions": desk.positions[:30],
        "trade_alerts": trade_alerts(desk, t), "feed_alert": feed_alert(t),
        "realised_today": desk.realised_today(t),
        "summary": _with_day_counts(day_summary(t), tl := day_timeline(t)), "timeline": tl, "pulse": pulse.view(t), "gap_note": S.get("gap_note"), "hours": (hb := hour_boxes(t, rules, tl)), "day_verdict": day_verdict(t, rules, tl, hb, (fh := first_hour_box(t, rules))), "_rv": _add_reviews(tl, t, hb, fh), "opening": opening_box(t, rules), "first_hour": fh, "choppy": day_choppy(t, rules), "glitches": [] if dry() else GLITCH.view(), "guide": guide(t, guard, rules), "auto": auto_paper(guard), "live_on": lt.switch().get("on", False) and lt.configured(),
        "report": day_report(t) if day_over(t) else None, "catchup": None if dry() else S.get("catchup"), "scalp": scalp_box(t, rules, desk), "candle_note": S.get("candle_note"), "dry_done": S["dry_done"],
        "day_progress": (max(0.0, min(1.0, (t - S["mock"].clock.start_day) / 22500)) if dry() else None),
    }


def scalp_box(t: float, rules: dict, desk: Desk) -> dict | None:
    """Opening scalp card (user, 2026-12-15): the WATCH-ONLY setups, their checks right now, and today's watched trade
    (the desk's own, else the catch-up replay's when the desk wasn't running yet at that candle). Display only."""
    sets = [x for x in rules.get("setups", []) if (x.get("watch_only") or x.get("scalp")) and x.get("enabled", True) is not False]
    if not sets:
        return None
    ids = {x["id"] for x in sets}
    w0, w1 = sets[0].get("not_before", "09:25"), sets[0].get("until", "10:30")
    ex = sets[0].get("exits") or {}
    def row(p, src):
        return {"src": src, "side": p.get("side"), "contract": p.get("contract"), "buy_time": p.get("buy_time") or _hm(p["opened"]),
                "buy": p.get("buy", p.get("entry_premium")), "sl": (p.get("raw") or p).get("sl_premium"),
                "target": (p.get("raw") or p).get("target_premium"), "status": p.get("status"),
                "sell_time": p.get("sell_time") or (_hm(p["closed"]) if p.get("closed") else None),
                "sell": p.get("sell", p.get("exit_premium")), "ltp": p.get("ltp"),
                "reason": p.get("reason") or p.get("exit_reason"), "pts": p.get("option_pts", p.get("pnl_pts")),
                "inr": p.get("pnl_inr"), "nifty_in": p.get("nifty_in", p.get("entry_spot"))}
    is_scalp = lambda p: (p.get("setup") in ids) or "WATCH ONLY" in str(p.get("note") or "")
    mine = [row(p, "desk") for p in sorted(desk.today_positions(t) + desk.today_positions(t, observed=True),
                                            key=lambda p: p["opened"]) if is_scalp(p)]
    rep = [] if mine or dry() else [row(p, "replay") for p in ((S.get("catchup") or {}).get("trades") or [])
                                    if is_scalp({**(p.get("raw") or {}), "note": p.get("note")})]
    snap = S.get("snapshot") or {}
    now_ = []
    for x in sets:
        v = snap.get(x["id"])
        if isinstance(v, dict):
            now_.append({"side": x["side"], "label": x.get("label") or x["id"], "passed": v.get("passed"), "total": v.get("total"),
                         "missing": [f"{c['a']} {c['op']} {c.get('b')} (now {c.get('a_val')} vs {c.get('b_val')})"
                                     for c in v.get("conditions", []) if not c.get("pass")]})
    hm_ = datetime.fromtimestamp(t, IST).strftime("%H:%M")
    phase = "before" if hm_ < w0 else "open" if hm_ <= w1 else "done"
    return {"window": f"{w0}–{w1}", "until": w1, "phase": phase,
            "sl": (ex.get("sl") or {}).get("value"), "target": (ex.get("target") or {}).get("normal"),
            "per_day": sets[0].get("max_per_day"), "watch_only": any(x.get("watch_only") for x in sets),
            "trades": mine or rep, "now": now_}


@app.get("/api/catchup")
def api_catchup():
    return S.get("catchup") or {"ready": False, "why": "not computed yet (needs Groww connected and a closed 5-min candle today)"}


@app.get("/api/report")
def api_report():
    return day_report(now())


@app.get("/trades", response_class=HTMLResponse)
def trades_page():
    return FileResponse(ROOT / "static" / "trades.html", headers={"Cache-Control": "no-store"})


@app.get("/api/trades")
def api_trades(date: str | None = None):
    """The trade journal page (user, 2026-12-09): every trade today in time order with its full review.
    ?date=YYYY-MM-DD shows an archived day from History (user, 2026-12-10)."""
    if date and date != S["day"]:
        a = archive.load(date) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else None
        if not a:
            raise HTTPException(404, "No archive for that day (kept for 31 days)")
        return a
    return trades_payload(now())


def trades_payload(t: float) -> dict:
    rules = load("rules.yaml")
    tl = day_timeline(t)
    hb, fh = hour_boxes(t, rules, tl), first_hour_box(t, rules)
    _add_reviews(tl, t, hb, fh)
    day = ist_date(int(t))
    for r in tl["rows"]:
        sg = _find_sig(r, t) or {}
        st = sg.get("strength") or {}
        r["setup"] = _setup_name(sg.get("setup")) if sg else None
        r["votes"] = {"for": st.get(r["side"]), "total": st.get("total")} if st.get("total") else None
        r["mins"] = (_mins(r["out"]) - _mins(r["in"])) if r.get("out") else None
        h = next((x for x in hb if x["from"] <= r["in"] < x["to"] and x["kind"] != "wait"), None)
        r["hour"] = {"name": f"{h['from']}–{h['to']}", "verdict": h["verdict"]} if h else (
            {"name": FH_NAME, "verdict": fh.get("verdict") or "⏳ forming"} if fh and r["in"] < FH_END else None)
        r.pop("sig", None)
    c5 = [b for b in (S["candles"].get("5m") or []) if ist_date(b["t"]) == day and b["t"] <= t]
    return {"date": (lambda d: f"{d:%a}, {d.day} {d:%b %Y}")(datetime.fromtimestamp(t, IST)), "at": _hm(t), "rows": tl["rows"],
            "totals": {k: tl[k] for k in ("all", "taken", "missed", "watched")}, "not_taken": tl.get("not_taken", []),
            "hours": inst.info()["hours"], "day_verdict": day_verdict(t, rules, tl, hb, fh), "candles": [{"t": b["t"], "c": b["c"], "h": b["h"], "l": b["l"]} for b in c5]}


def _day_end(day: str) -> float:
    """15:35 IST on that day: everything (exits by 15:20, verdict at 15:30) is final by then."""
    h, m = divmod(inst.CLOSE[0] * 60 + inst.CLOSE[1] + 5, 60)  # NIFTY 15:35 · Natural Gas 24:00 → next day 00:00
    d = datetime.fromisoformat(day).replace(tzinfo=IST) + timedelta(hours=h, minutes=m)
    return d.timestamp()


def archive_day(t: float) -> bool:
    """Save the day's whole journal for the History page (user, 2026-12-10). Skips days with nothing in them."""
    try:
        p = trades_payload(t)
        if not p["rows"] and not p["candles"]:
            return True  # weekend / holiday: nothing to keep
        rules = load("rules.yaml")
        tl = day_timeline(t)
        old = archive.load(str(ist_date(int(t))))
        if old and len(old.get("rows", [])) > len(p["rows"]):
            return True  # never replace a fuller copy (e.g. a restart before the replay finished)
        p.update(day=str(ist_date(int(t))), archived_at=time.time(), archived=True,
                 hours=hour_boxes(t, rules, tl), first_hour=first_hour_box(t, rules), opening=opening_box(t, rules))
        archive.save(p["day"], p)
        return True
    except Exception as e:  # noqa: BLE001 — never let the archive stop the desk
        GLITCH.fail("archive", f"{type(e).__name__}: {e}"[:300])
        return False


def backfill(t: float) -> bool:
    """Rebuild archives for past days the desk never archived (it was off at midnight), from the journal, the
    replay file data/catchup/<date>.json and the NIFTY candles already loaded (~10 sessions)."""
    today = ist_date(int(t))
    try:
        archive.prune(today)  # older than 31 days: removed (also done every midnight)
    except OSError:
        pass
    have = {str(ist_date(b["t"])) for b in S["candles"].get("5m") or []}
    keep_desk, keep_cu = S["desk"], S.get("catchup")
    try:
        for back in range(1, archive.KEEP_DAYS + 1):
            day = str(today - timedelta(days=back))
            if archive.has(day) or day not in have:
                continue
            f = DATA / "catchup" / f"{day}.json"
            if not f.exists() and not (DATA / "reports" / f"{day}.json").exists():
                continue  # the desk didn't run that day: nothing of ours to keep
            trades = json.loads(f.read_text()) if f.exists() else []
            te = _day_end(day)
            S["desk"] = Desk(journal_on=False).restore_today(te, _day_qty())
            S["catchup"] = freeze_view(trades, day)
            archive_day(te)
    finally:
        S["desk"], S["catchup"] = keep_desk, keep_cu
    return True


def freeze_view(trades: list[dict], day: str) -> dict:
    """The saved replay trades of a past day, shaped like a live replay result (read only, nothing written)."""
    qty = _day_qty()
    out = []
    for x in trades:
        x = dict(x)
        if x.get("qty") and x["qty"] != qty:
            px = x.get("sell") if x.get("sell") is not None else x.get("ltp")
            x["qty"], x["pnl_inr"] = qty, round((px - x["buy"]) * qty) if px is not None else 0
        out.append(x)
    seen = json.loads((DATA / "live_since.json").read_text()) if (DATA / "live_since.json").exists() else {}
    return {"ready": True, "trades": sorted(out, key=lambda x: x["buy_time"]), "not_taken": [], "assumptions": [],
            "live_since": _hm(seen[day]) if day in seen else None}


def rollover(t: float) -> None:
    """User, 2026-12-10: every morning the desk starts BLANK. At the first tick of a new IST day yesterday's journal
    is archived (History page) and today's screen is cleared: no trades, signals, replay, pulse or notes from
    yesterday. Data older than 31 days is deleted."""
    today = str(ist_date(int(t)))
    if S.get("day") == today:
        return
    old = S.get("day")
    if old:
        archive_day(_day_end(old))  # final copy of yesterday, from what the desk still holds in memory
    S.update(day=today, desk=Desk().restore_today(t, _day_qty()), catchup=None, catchup_bar=None, gap_note=None,
             report_saved=None, archived=None, backfilled=None, live_since_day=None, live_since=None, snapshot={},
             last_eval_bar=None, watch=None)
    pulse.reset()
    try:
        gone = archive.prune(datetime.fromtimestamp(t, IST).date())
        if gone:
            journal("archive_prune", removed=gone[:50])
    except OSError as e:
        GLITCH.fail("archive", f"prune: {e}"[:300])


@app.get("/history", response_class=HTMLResponse)
def history_page():
    return FileResponse(ROOT / "static" / "history.html", headers={"Cache-Control": "no-store"})


@app.get("/api/history")
def api_history():
    return archive.history(datetime.fromisoformat(S["day"]).date())


@app.get("/api/candles")
def api_candles(tf: str = "5m", limit: int = 400):
    if tf not in TF_SECONDS:
        raise HTTPException(400, "tf must be 5m or 15m")
    allc = S["candles"][tf]
    c = allc[-limit:]
    closes = [b["c"] for b in allc]
    off = len(closes) - len(c)
    e9, e15, e20 = (ema(closes, n)[off:] for n in (9, 15, 20))
    st = Series(allc, load("rules.yaml")).get("supertrend_dir")[off:] if allc else []
    return {"tf": tf, "feed": S["provider"].name, "candles": c, "ema9": e9, "ema15": e15, "ema20": e20,
            "supertrend_dir": st}


@app.post("/api/refresh")
async def force_refresh():
    await tick()
    return {"ok": True}


# ── rules ────────────────────────────────────────────────────────────────────
@app.get("/api/rules")
def api_rules():
    r = load("rules.yaml")
    return {"rules": r, "errors": validate(r)}


@app.get("/api/backtest")
def api_backtest():
    """Price rules only, on the candles the Groww feed has loaded (Groww has no historical option
    chain, so R4–R8 can't be replayed)."""
    r = load("rules.yaml")
    errs = validate(r)
    if errs:
        raise HTTPException(400, {"errors": errs})
    cs = S["candles"]
    if not cs["5m"]:
        raise HTTPException(409, "No Groww candles loaded yet.")
    res = Engine(r).backtest(cs)
    res.update(feed=S["provider"].name, days=len({ist_date(b["t"]) for b in cs["5m"]}),
               note="Price rules only (R1–R3, R13–R18, R10 exits), index points. R4–R8 need the live option chain.")
    return res


# ── approvals & orders ───────────────────────────────────────────────────────
def _find(sig_id: str) -> dict:
    for s in S["desk"].signals:
        if s["id"] == sig_id:
            return s
    raise HTTPException(404, "signal not found")


@app.post("/api/signals/{sig_id}/reject")
def reject(sig_id: str):
    s = _find(sig_id)
    if s["status"] == "pending":
        s["status"] = "rejected"
    if dry():
        S["mock"].clock.resume()
    return s


@app.post("/api/signals/{sig_id}/approve")
async def approve(sig_id: str, body: dict = Body(default={})):
    s = _find(sig_id)
    guard = effective_guard()
    desk: Desk = S["desk"]
    t = now()
    desk.expire(guard, t)
    v = desk.check_guardrails(guard, s, t)
    if v:
        raise HTTPException(409, {"blocked_by": v})
    mode = guard.get("mode")
    if mode == "paper":
        s["status"] = "approved"
        pos = desk.open_paper(s, t)
        if dry():
            S["mock"].clock.resume()
        return {"signal": s, "position": pos}
    if mode == "live_approval" and not dry():
        if body.get("confirm") != s["contract"]:
            raise HTTPException(400, "Live order needs confirm = exact contract text.")
        spec = load("groww_tools.yaml").get("place_order") or {}
        if not spec.get("tool"):
            raise HTTPException(409, {"blocked_by": ["place_order tool not mapped in config/groww_tools.yaml"]})
        subs = {"trading_symbol": s["trading_symbol"], "quantity": s["qty"], "price": s["entry_premium"],
                "transaction_type": "BUY", "product": guard.get("product", "MIS"),
                "order_type": guard.get("order_type", "LIMIT")}
        args = {k: (v.format(**subs) if isinstance(v, str) else v) for k, v in (spec.get("args") or {}).items()}
        s["status"] = "approved"
        journal("live_order_request", id=sig_id, tool=spec["tool"], args=args)
        try:
            res = await mcp.call_tool(spec["tool"], args)
        except MCPError as e:
            s["status"] = "order_failed"
            journal("live_order_error", id=sig_id, error=str(e))
            raise HTTPException(502, str(e))
        journal("live_order_response", id=sig_id, response=res)
        pos = desk.open_paper(s, t)
        pos.update(kind="live", broker_response=res)
        return {"signal": s, "position": pos}
    raise HTTPException(409, {"blocked_by": [f"mode is {mode}: no orders"]})


@app.post("/api/kill")
def kill_switch(body: dict = Body(default={})):
    """The UI button toggles it (user, 2026-12-08): on = stop all new trades today, off = start trading again."""
    on = bool(body.get("on", True))
    # user, 2026-12-11: starting trading only makes sense in market hours (15 min before the open → close); stopping is
    # always allowed (a safety switch)
    if not on and not dry() and not inst.session(now())["can_trade"]:
        ses = inst.session(now())
        raise HTTPException(409, f"Market closed: trading can be started from {ses['unlock_label']} ({ses['opens_label']} open)")
    # this desk only (user, 2026-12-10: each user has their own desk); config/guardrails.yaml kill_switch stays a global stop
    KILL_FILE.write_text(json.dumps({"on": on}))
    if on and lt.switch().get("on"):
        lt.set_switch(False)   # user, 2026-12-11: stopping trading also ends Live; starting again begins in Paper mode
    if on:
        for s in S["desk"].signals:
            if s["status"] == "pending":
                s["status"] = "expired"
    journal("kill_switch_on" if on else "kill_switch_off")
    S["wake"] = 0
    return {"ok": True, "kill_switch": on}


@app.post("/api/mode")
def set_mode(body: dict = Body(default={})):
    """User, 2026-12-11: Paper or Live, one at a time, only while trading is started. Live is switched on only on the
    /live page (its checklist); this endpoint can only move a desk back to Paper."""
    if body.get("mode") != "paper":
        raise HTTPException(400, "Live is switched on from the Live page (all checks must pass).")
    if lt.switch().get("on"):
        lt.set_switch(False)
    return {"ok": True, "mode": "paper"}


@app.get("/api/journal")
def api_journal(limit: int = 200):
    if not JOURNAL.exists():
        return []
    return [json.loads(x) for x in JOURNAL.read_text().splitlines()[-limit:]]
