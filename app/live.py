"""Live orders on Groww (user, 2026-12-11: Groww Trade API, TOTP login, FULLY AUTOMATIC, no ₹ day cap, every user
can go live on their own desk with their own key).

The desk keeps deciding trades exactly as in paper (rules, one at a time, last entry 14:30, square-off 15:00, the
in-trade rules). This module MIRRORS every counted paper trade into real orders:

  1. entry   : BUY MARKET, NRML, 1 lot (lot size from Groww's instrument list), right after the desk takes the trade
  2. at fill : the paper trade adopts the real fill price; an OCO order goes to Groww: target +20 / stop −20 option pts
               (held by Groww, so it protects the trade even if the Mac sleeps, the internet drops or the IP changes)
  3. target raised to +30 by the in-trade rules → the OCO target is modified
  4. desk exits (early exit, 15:00 square-off) → OCO cancelled, SELL MARKET for what Groww says is still held
  5. OCO hit at Groww → the paper trade is closed at the real fill
  Before ANY sell the desk asks Groww how many lots are still held and never sells more (no accidental short).

Watched trades (after 14:30), replay/adopted trades and trades from before Live was switched on are never sent.
Safety: Stop trading (kill switch), Live OFF, or a changed internet IP stop NEW live entries; exits always go out.
Claude never runs this against Groww: only the user's desk does, after the user saved their key and switched Live on.

Files (per desk): .secrets/groww_trade.json {api_key, totp_secret, ip} (chmod 600), .secrets/groww_trade_token.json,
data/live.json {on, since}. Groww docs: https://groww.in/trade-api/docs/curl
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
from pathlib import Path
import os
import struct
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

import httpx

from . import instrument as inst
from .indicators import IST
from .paths import DATA, SECRETS
from .trading import journal

BASE = os.environ.get("GROWW_TRADE_BASE", "https://api.groww.in")   # a test server can stand in (tests only)
INSTRUMENTS_URL = os.environ.get("GROWW_INSTRUMENTS_URL", "https://growwapi-assets.groww.in/instruments/instrument.csv")
IP_URL = os.environ.get("DESK_IP_URL", "https://api.ipify.org")
CRED = SECRETS / "groww_trade.json"
TOKEN = SECRETS / "groww_trade_token.json"
SWITCH = DATA / "live.json"
INSTR_DIR = inst.CSV_DIR   # shared by every desk (app/instrument.py)
DONE = ("EXECUTED", "COMPLETED")
DEAD = ("REJECTED", "FAILED", "CANCELLED")
SEG, EXCH = inst.I["segment"], inst.I["exchange"]   # NIFTY/BANKNIFTY: FNO NSE · SENSEX: FNO BSE · NATURALGAS: COMMODITY MCX
ENTRY_WINDOW = 90   # a paper trade older than this is never sent (restart, sleep, adopted trades)

STATE: dict = {"alerts": [], "ip_now": None, "ip_checked": 0, "ip_ok": None, "last_error": None, "checked": {}}


class LiveError(Exception):
    def __init__(self, msg: str, code: str = ""):
        super().__init__(msg)
        self.code = code


# ── settings ─────────────────────────────────────────────────────────────────────────────────────────────────────
def creds() -> dict:
    try:
        return json.loads(CRED.read_text())
    except (OSError, ValueError):
        return {}


def save_creds(api_key: str | None, totp_secret: str | None, ip: str) -> None:
    c = creds()
    if api_key:
        c["api_key"] = api_key.strip()
    if totp_secret:
        c["totp_secret"] = totp_secret.replace(" ", "").strip().upper()
    c["ip"] = ip.strip()
    SECRETS.mkdir(parents=True, exist_ok=True)
    tmp = CRED.with_suffix(".tmp")
    tmp.write_text(json.dumps(c))
    tmp.chmod(0o600)
    tmp.replace(CRED)
    TOKEN.unlink(missing_ok=True)


def _write_creds(c: dict) -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    tmp = CRED.with_suffix(".tmp")
    tmp.write_text(json.dumps(c))
    tmp.chmod(0o600)
    tmp.replace(CRED)


def ip_confirmed() -> str | None:
    """User, 2026-12-11: the IP the user ticked "I have registered this on Groww" for (cleared after a GA005 rejection)."""
    return creds().get("ip_confirmed")


def confirm_ip(ip: str) -> None:
    c = creds()
    c.update(ip=ip, ip_confirmed=ip, ip_confirmed_at=time.time())
    _write_creds(c)


def _desk_root() -> Path:
    """This user's desk folder: NIFTY desk = DATA itself; other instruments live in <DATA>/inst/<KEY>."""
    return DATA.parent.parent if DATA.parent.name == "inst" else DATA


def all_switches() -> list[Path]:
    """The Live switch of every instrument desk of this user (they share one Groww key and one IP)."""
    root = _desk_root()
    return [root / "live.json"] + sorted((root / "inst").glob("*/live.json"))


IP_STEPS = ("Groww accepts API orders only from an IP registered on your Groww account. Open groww.in → Trading APIs, "
            "add your internet IP in the static IP section, then on this desk's Live page tick “I have registered this IP "
            "on Groww” and switch Live ON again.")


def ip_rejected(err: str) -> None:
    """User, 2026-12-11: Groww refused an order for the IP (GA005): stop live entries on EVERY desk of this user, so the
    next signals don't hit the same wall, and ask for the IP to be registered and confirmed again."""
    why = f"Groww rejected a live order: no registered IP ({err[:120]})"
    for f in all_switches():
        try:
            cur = json.loads(f.read_text()) if f.exists() else {}
        except (OSError, ValueError):
            cur = {}
        if cur.get("on") or f == SWITCH:
            f.write_text(json.dumps({"on": False, "since": time.time(), "why": why}))
    c = creds()
    c.pop("ip_confirmed", None)
    _write_creds(c)
    journal("live_off", why=why)
    alert(f"⛔ LIVE switched OFF on all your desks: {why}. {IP_STEPS}")


def is_ip_error(err: str) -> bool:
    e = err.lower()
    return "ga005" in e or "registered ip" in e or "register your ip" in e


def switch() -> dict:
    try:
        return json.loads(SWITCH.read_text())
    except (OSError, ValueError):
        return {"on": False}


def set_switch(on: bool) -> None:
    SWITCH.write_text(json.dumps({"on": on, "since": time.time()}))
    journal("live_on" if on else "live_off")
    alert(("🔴 LIVE trading switched ON: rule trades now place real Groww orders." if on
           else "Live trading switched OFF: new trades are paper only. An open live trade is still managed."), "info")


def configured() -> bool:
    c = creds()
    return bool(c.get("api_key") and c.get("totp_secret"))


def alert(msg: str, level: str = "error") -> None:
    a = STATE["alerts"]
    if a and a[-1]["msg"] == msg and time.time() - a[-1]["t"] < 600:
        return
    a.append({"t": time.time(), "msg": msg, "level": level})
    del a[:-30]
    journal("live_alert", msg=msg, level=level)
    if level in ("error", "warn") and sys.platform == "darwin" and not os.environ.get("DESK_HOSTED") and not os.environ.get("DESK_PASSWORD"):
        try:  # Mac: a notification with sound, so it's seen even when the desk isn't on screen
            safe = msg.replace('"', "'")[:200]
            subprocess.Popen(["osascript", "-e", f'display notification "{safe}" with title "{inst.NAME} desk: LIVE" sound name "Sosumi"'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


# ── TOTP (RFC 6238, what authenticator apps use) ─────────────────────────────────────────────────────────────────
def totp(secret: str, t: float | None = None) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    counter = struct.pack(">Q", int((t or time.time()) // 30))
    h = hmac.new(key, counter, hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


# ── Groww Trade API ───────────────────────────────────────────────────────────────────────────────────────────────
_cl: dict = {"loop": None, "c": None}


def _client_() -> httpx.AsyncClient:
    import asyncio
    loop = asyncio.get_running_loop()
    if _cl["loop"] is not loop:   # one client per event loop
        _cl.update(loop=loop, c=httpx.AsyncClient(timeout=15))
    return _cl["c"]


def _next_6am() -> float:
    n = datetime.now(IST)
    six = n.replace(hour=6, minute=0, second=0, microsecond=0)
    return (six if n < six else six + timedelta(days=1)).timestamp()


async def token(force: bool = False) -> str:
    if not force:
        try:
            tk = json.loads(TOKEN.read_text())
            if tk.get("exp", 0) - 60 > time.time():
                return tk["token"]
        except (OSError, ValueError, KeyError):
            pass
    c = creds()
    if not configured():
        raise LiveError("Groww Trade API key / TOTP secret not saved (Live page)")
    r = await _client_().post(f"{BASE}/v1/token/api/access", json={"key_type": "totp", "totp": totp(c["totp_secret"])},
                           headers={"Authorization": f"Bearer {c['api_key']}", "Content-Type": "application/json",
                                    "Accept": "application/json", "X-API-VERSION": "1.0"})
    data = _json(r)
    p = data.get("payload") if isinstance(data.get("payload"), dict) else data
    tok = p.get("token") or p.get("access_token")
    if not tok:
        raise LiveError(f"Groww login failed: {_err(data) or r.status_code}")
    exp = _next_6am()
    try:
        exp = min(exp, datetime.fromisoformat(str(p["expiry"])).replace(tzinfo=IST).timestamp()) if p.get("expiry") else exp
    except (ValueError, TypeError):
        pass
    TOKEN.write_text(json.dumps({"token": tok, "exp": exp}))
    TOKEN.chmod(0o600)
    return tok


def _json(r: httpx.Response) -> dict:
    try:
        return r.json()
    except ValueError:
        return {"status": "FAILURE", "error": {"message": f"HTTP {r.status_code}: {r.text[:200]}"}}


def _err(d: dict) -> str:
    e = d.get("error") or {}
    return f"{e.get('code', '')} {e.get('message', '')}".strip() if isinstance(e, dict) else str(e)


async def call(method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> dict:
    for attempt in (0, 1):
        tok = await token(force=attempt == 1)
        r = await _client_().request(method, f"{BASE}{path}", params=params, json=body,
                                  headers={"Authorization": f"Bearer {tok}", "Accept": "application/json",
                                           "X-API-VERSION": "1.0", "Content-Type": "application/json"})
        d = _json(r)
        if r.status_code in (401, 403) and attempt == 0 and "GA005" not in _err(d):
            continue  # token expired: log in again once
        if r.status_code >= 400 or d.get("status") == "FAILURE":
            raise LiveError(_err(d) or f"HTTP {r.status_code}", (d.get("error") or {}).get("code", "") if isinstance(d.get("error"), dict) else "")
        return d.get("payload", d) if isinstance(d, dict) else {}
    raise LiveError("Groww login failed")


SEG_NAME = {"FNO": "F&O (futures & options)", "COMMODITY": "Commodity", "CASH": "Equity cash"}
ACCOUNT = DATA / "groww_account.json"   # last segment check, so the page shows it after a restart
# user, 2026-12-11: money on the Groww account. Live needs at least MIN_BALANCE available for buying options (less can't
# hold a position worth trading); the suggestion per desk is the user's own guidance, shown on the Live page.
MIN_BALANCE = 10_000
SUGGEST = {"NIFTY": "₹15,000–20,000", "BANKNIFTY": "₹20,000 or more", "SENSEX": "₹10,000–20,000", "NATURALGAS": "₹20,000–30,000"}


def _num(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _balance(m: dict) -> tuple[float | None, str]:
    """Money available to BUY options for this desk (Groww /v1/margins/detail/user, rupees). F&O desks:
    fno_margin_details.option_buy_balance_available. Commodity: Groww's docs list no commodity field, so a commodity
    option-buy field is used if the answer has one, else clear_cash."""
    if SEG == "COMMODITY":
        for k, v in m.items():
            if "commodity" in k and isinstance(v, dict):
                for kk, vv in v.items():
                    if "option_buy" in kk and _num(vv) is not None:
                        return _num(vv), "commodity option-buy balance"
        return _num(m.get("clear_cash")), "clear cash"
    b = _num((m.get("fno_margin_details") or {}).get("option_buy_balance_available"))
    return (b, "F&O option-buy balance") if b is not None else (_num(m.get("clear_cash")), "clear cash")


async def account_check(force: bool = False) -> dict:
    """User, 2026-12-11: is this desk's segment enabled on the user's Groww account? Read-only (/v1/user/detail:
    active_segments e.g. CASH/FNO/COMMODITY, nse_enabled, bse_enabled). Re-checked every 30 min while Live is ON."""
    old = STATE.get("account") or _account_saved()
    if not force and old and "balance" in old and time.time() - old.get("t", 0) < 1800:   # old saves had no balance
        return old
    try:
        u = await call("GET", "/v1/user/detail")
    except (LiveError, httpx.HTTPError) as e:
        a = {**(old or {}), "t": time.time(), "error": str(e)[:160]}
        STATE["account"] = a
        return a
    segs = [str(x).upper() for x in (u.get("active_segments") or [])]
    exch_ok = {"NSE": u.get("nse_enabled"), "BSE": u.get("bse_enabled")}.get(EXCH, True)
    seg_ok = SEG in segs
    missing = []
    if not seg_ok:
        missing.append(f"the {SEG_NAME.get(SEG, SEG)} segment")
    if exch_ok is False:
        missing.append(f"trading on {EXCH}")
    bal, bal_kind, bal_err = None, "", None
    try:
        m = await call("GET", "/v1/margins/detail/user")   # read-only: money available on the account
        bal, bal_kind = _balance(m)
    except (LiveError, httpx.HTTPError) as e:
        bal_err = str(e)[:160]
    a = {"t": time.time(), "segments": segs, "nse": u.get("nse_enabled"), "bse": u.get("bse_enabled"),
         "need": f"{SEG_NAME.get(SEG, SEG)} on {EXCH}", "ok": not missing, "missing": missing, "error": None,
         "balance": bal, "balance_kind": bal_kind, "balance_error": bal_err,
         "balance_ok": bal is not None and bal >= MIN_BALANCE}
    STATE["account"] = a
    try:
        ACCOUNT.write_text(json.dumps(a))
    except OSError:
        pass
    if bal is not None and bal < MIN_BALANCE:
        alert(f"Groww balance is ₹{bal:,.0f}: below ₹{MIN_BALANCE:,}, so no live {inst.NAME} trades can be placed. Add money "
              f"on Groww (suggested for {inst.NAME}: {SUGGEST.get(inst.KEY, '₹10,000+')}). Trades stay paper.", "warn")
    if missing:
        alert(f"Your Groww account does not have {' and '.join(missing)} enabled, so live {inst.NAME} orders can't be placed. "
              f"Enable it in the Groww app (Profile → Segments / account settings), then test again. Trades stay paper.", "warn")
    return a


def _account_saved() -> dict | None:
    try:
        return json.loads(ACCOUNT.read_text())
    except (OSError, ValueError):
        return None


def account_view() -> dict | None:
    return STATE.get("account") or _account_saved()


async def place(symbol: str, qty: int, side: str, ref: str) -> dict:
    return await call("POST", "/v1/order/create", body={
        "trading_symbol": symbol, "quantity": int(qty), "validity": "DAY", "exchange": EXCH, "segment": SEG,
        "product": "NRML", "order_type": "MARKET", "transaction_type": side, "order_reference_id": ref})


async def detail(oid: str) -> dict:
    return await call("GET", f"/v1/order/detail/{oid}", params={"segment": SEG})


async def held(symbol: str) -> int:
    """Lots still held at Groww for this contract (net quantity of today's position)."""
    d = await call("GET", "/v1/positions/trading-symbol", params={"trading_symbol": symbol, "segment": SEG})
    return int(sum(float(p.get("quantity") or 0) for p in d.get("positions", []) if p.get("trading_symbol", symbol) == symbol))


async def last_sell(symbol: str, after: float) -> float | None:
    d = await call("GET", "/v1/order/list", params={"segment": SEG, "page": 0, "page_size": 100})
    best = None
    for o in d.get("order_list", []):
        if o.get("trading_symbol") == symbol and o.get("transaction_type") == "SELL" and o.get("order_status") in DONE \
                and o.get("average_fill_price"):
            best = best or o
    return float(best["average_fill_price"]) if best else None


def _tick(x: float) -> str:
    return f"{max(0.05, round(round(x / 0.05) * 0.05, 2)):.2f}"


async def oco_create(symbol: str, qty: int, target: float, stop: float, ref: str) -> dict:
    return await call("POST", "/v1/order-advance/create", body={
        "reference_id": ref, "smart_order_type": "OCO", "segment": SEG, "trading_symbol": symbol, "quantity": int(qty),
        "net_position_quantity": int(qty), "transaction_type": "SELL",
        "target": {"trigger_price": _tick(target), "order_type": "MARKET"},
        "stop_loss": {"trigger_price": _tick(stop), "order_type": "SL_M", "price": None},
        "product_type": "NRML", "exchange": EXCH, "duration": "DAY"})


async def oco_modify_target(oco_id: str, target: float) -> dict:
    return await call("PUT", f"/v1/order-advance/modify/{oco_id}",
                      body={"smart_order_type": "OCO", "segment": SEG, "target": {"trigger_price": _tick(target)}})


async def oco_cancel(oco_id: str) -> dict:
    return await call("POST", f"/v1/order-advance/cancel/{SEG}/OCO/{oco_id}")


# ── instruments: the exact Groww trading symbol and lot size ─────────────────────────────────────────────────────
_instr: dict = {"day": None, "rows": []}


async def instruments() -> list[dict]:
    day = str(date.today())
    if _instr["day"] == day:
        return _instr["rows"]
    INSTR_DIR.mkdir(parents=True, exist_ok=True)
    f = INSTR_DIR / f"{day}.csv"
    if not f.exists():
        r = await _client_().get(INSTRUMENTS_URL, timeout=60)
        r.raise_for_status()
        tmp = f.with_suffix(".part")
        tmp.write_text(r.text)
        tmp.replace(f)
        for old in INSTR_DIR.glob("*.csv"):
            if old != f:
                old.unlink(missing_ok=True)
    rows = [x for x in csv.DictReader(io.StringIO(f.read_text()))
            if x.get("segment") == SEG and x.get("exchange") == EXCH and x.get("underlying_symbol") == inst.SHORT
            and x.get("instrument_type") in ("CE", "PE")]
    _instr.update(day=day, rows=rows)
    return rows


def _expiry_of(p: dict) -> date | None:
    try:  # contract like "NIFTY 15 Dec 26050 PE"
        _, d, mon, *_ = p["contract"].split()
        n = datetime.now(IST).date()
        e = datetime.strptime(f"{d} {mon} {n.year}", "%d %b %Y").date()
        return e if e >= n - timedelta(days=1) else e.replace(year=n.year + 1)
    except (ValueError, KeyError):
        return None


async def contract(p: dict) -> tuple[str, int]:
    rows = await instruments()
    hit = next((x for x in rows if x["trading_symbol"] == p["trading_symbol"]), None)
    if not hit:
        exp = _expiry_of(p)
        hit = next((x for x in rows if x["instrument_type"] == p["side"] and float(x["strike_price"] or 0) == float(p["strike"])
                    and exp and x["expiry_date"][:10] == exp.isoformat()), None)
    if not hit:
        raise LiveError(f"{p['contract']} not found in Groww's instrument list")
    return hit["trading_symbol"], int(float(hit["lot_size"]))


# ── public IP watchdog ───────────────────────────────────────────────────────────────────────────────────────────
async def check_ip(force: bool = False) -> str | None:
    if not force and time.time() - STATE["ip_checked"] < 60:
        return STATE["ip_now"]
    STATE["ip_checked"] = time.time()
    try:
        r = await _client_().get(IP_URL, timeout=8)
        ip = r.text.strip()
    except httpx.HTTPError:
        return STATE["ip_now"]   # can't tell (internet down): keep the last answer
    reg = creds().get("ip")
    was = STATE["ip_ok"]
    STATE["ip_now"], STATE["ip_ok"] = ip, (not reg or ip == reg)
    if reg and ip != reg and was is not False:
        alert(f"Your internet IP changed: {reg} → {ip}. Groww will reject orders from this IP. New live trades are PAUSED. "
              f"Register {ip} on Groww (Trading APIs page), then click “I've registered the new IP” on the Live page.")
    elif reg and ip == reg and was is False:
        alert(f"Internet IP is back to the registered {reg}: live trading resumes.", "info")
    return ip


# ── the mirror: paper trade → real orders ────────────────────────────────────────────────────────────────────────
def _save(p: dict, **kw) -> None:
    journal("paper_update", id=p["id"], **kw)


def _close_paper(p: dict, fill: float, why: str, t: float) -> None:
    upd = {"exit_premium": round(fill, 2), "pnl_pts": round(fill - p["entry_premium"], 2)}
    upd["pnl_inr"] = round(upd["pnl_pts"] * p["qty"], 0)
    if p["status"] == "open":
        upd.update(status="closed", closed=t, exit_reason=why, exit_spot=p.get("spot_now"))
    p.update(upd)
    _save(p, **upd, live=p["live"])


async def sync(desk, t: float, guard: dict) -> None:
    sw = switch()
    if configured() and sw.get("on"):
        await account_check()   # every 30 min while Live is ON: is this desk's segment still enabled on Groww?
    if not configured() or not desk.positions:
        if sw.get("on"):
            await check_ip()
        return
    await check_ip()
    for p in desk.positions:
        L = p.get("live")
        if not L:
            if not (sw.get("on") and p["status"] == "open" and p.get("kind") == "paper" and not p.get("observed")
                    and p.get("opened", 0) >= sw.get("since", 1e18) and t - p.get("opened", 0) < ENTRY_WINDOW):
                continue
            if guard.get("kill_switch"):
                p["live"] = {"state": "skipped", "why": "Stop trading is on"}
            elif STATE["ip_ok"] is False:
                p["live"] = {"state": "skipped", "why": f"internet IP changed to {STATE['ip_now']} (not registered)"}
                alert(f"Live entry for {p['contract']} skipped: your internet IP is now {STATE['ip_now']}. {IP_STEPS}")
            elif (acc := await account_check()) and acc.get("ok") is False:
                # user, 2026-12-11: the desk's segment (F&O on NSE/BSE, Commodity on MCX) must be enabled on Groww
                p["live"] = {"state": "skipped", "why": f"Groww account: {' and '.join(acc['missing'])} not enabled"}
                alert(f"Live entry for {p['contract']} skipped (paper only): your Groww account does not have "
                      f"{' and '.join(acc['missing'])} enabled.", "warn")
            elif not acc or not acc.get("balance_ok"):
                # user, 2026-12-11: at least ₹10,000 available on Groww, else no live entry
                bal = (acc or {}).get("balance")
                p["live"] = {"state": "skipped", "why": f"Groww balance {'unknown' if bal is None else f'₹{bal:,.0f}'} "
                                                        f"(needs ₹{MIN_BALANCE:,}+)"}
                alert(f"Live entry for {p['contract']} skipped (paper only): Groww balance "
                      f"{'could not be read' if bal is None else f'is ₹{bal:,.0f}'}; at least ₹{MIN_BALANCE:,} is needed.", "warn")
            elif not ip_confirmed() or (STATE["ip_now"] and ip_confirmed() != STATE["ip_now"]):
                # user, 2026-12-11: no live order until the user confirmed this exact IP is registered on Groww
                p["live"] = {"state": "skipped", "why": "IP not confirmed as registered on Groww"}
                alert(f"Live entry for {p['contract']} skipped (paper only): the IP {STATE['ip_now'] or ''} is not confirmed as "
                      f"registered on Groww. {IP_STEPS}")
                alert(f"Trade {p['contract']} NOT sent to Groww: your internet IP changed. It runs as paper only.")
            else:
                await _enter(p, t)
            _save(p, live=p["live"])
            continue
        try:
            await _step(p, L, t)
        except LiveError as e:
            STATE["last_error"] = str(e)
            if L["state"] in ("protected", "exit_sent", "entry_sent"):
                alert(f"Groww error on the LIVE trade {p['contract']}: {e}. Check it in the Groww app.", "warn")


async def _enter(p: dict, t: float) -> None:
    try:
        sym, lot = await contract(p)
        qty = max(1, int(p.get("lots", 1))) * lot
        o = await place(sym, qty, "BUY", f"D{p['id'][:8]}E1")
        p["live"] = {"state": "entry_sent", "symbol": sym, "qty": qty, "entry_oid": o.get("groww_order_id"), "sent": t,
                     "status": o.get("order_status")}
        alert(f"🔴 LIVE BUY sent: {sym} × {qty} (market).", "info")
    except (LiveError, httpx.HTTPError) as e:
        p["live"] = {"state": "failed", "why": str(e)}
        alert(f"Groww REJECTED the live entry for {p['contract']}: {e}. The trade runs as paper only.")
        if is_ip_error(str(e)):
            ip_rejected(str(e))


async def _step(p: dict, L: dict, t: float) -> None:
    st = L["state"]
    if st == "entry_sent":
        d = await detail(L["entry_oid"])
        L["status"] = d.get("order_status")
        if d.get("order_status") in DONE and d.get("average_fill_price"):
            fill = float(d["average_fill_price"])
            shift = fill - p["entry_premium"]
            p.update(entry_premium=round(fill, 2), target_premium=round(p["target_premium"] + shift, 2),
                     sl_premium=round(p["sl_premium"] + shift, 2), qty=L["qty"])
            L.update(state="filled", fill=fill, filled_at=t)
            _save(p, entry_premium=p["entry_premium"], target_premium=p["target_premium"], sl_premium=p["sl_premium"],
                  qty=p["qty"], live=L)
            alert(f"🔴 LIVE bought {L['symbol']} × {L['qty']} at ₹{fill:.2f}.", "info")
            st = "filled"
        elif d.get("order_status") in DEAD:
            L.update(state="failed", why=d.get("remark") or d.get("order_status"))
            _save(p, live=L)
            alert(f"Groww {d.get('order_status')} the live entry for {p['contract']}: {d.get('remark') or ''}. Paper only.")
            return
        elif t - L.get("sent", t) > 60 and not L.get("slow_alerted"):
            L["slow_alerted"] = True
            alert(f"The live BUY for {p['contract']} isn't filled after a minute ({d.get('order_status')}). Check the Groww app.", "warn")
            return
        else:
            return
    if st == "filled":
        if p["status"] == "open":
            o = await oco_create(L["symbol"], L["qty"], p["target_premium"], p["sl_premium"], f"D{p['id'][:8]}O1")
            L.update(state="protected", oco_id=o.get("smart_order_id"), oco_target=p["target_premium"], oco_stop=p["sl_premium"])
            _save(p, live=L)
            alert(f"Target ₹{p['target_premium']:.2f} and stop-loss ₹{p['sl_premium']:.2f} placed at Groww (OCO).", "info")
            return
        L["state"] = "protected"  # the desk already closed it: go straight to the exit
        st = "protected"
    if st == "protected":
        if p["status"] == "open":
            if L.get("oco_id") and abs(p["target_premium"] - L.get("oco_target", 0)) >= 0.05:
                await oco_modify_target(L["oco_id"], p["target_premium"])
                L["oco_target"] = p["target_premium"]
                _save(p, live=L)
                alert(f"Groww target moved to ₹{p['target_premium']:.2f} (in-trade rule).", "info")
            if t - STATE["checked"].get(p["id"], 0) >= 5:
                STATE["checked"][p["id"]] = t
                if await held(L["symbol"]) <= 0:  # Groww's OCO already sold it
                    fill = await last_sell(L["symbol"], L.get("filled_at", 0)) or p.get("ltp") or p["entry_premium"]
                    why = "target at Groww" if fill >= p["entry_premium"] else "stop loss at Groww"
                    L.update(state="closed", exit_fill=fill, exit_by="groww_oco")
                    _close_paper(p, fill, why, t)
                    alert(f"LIVE trade closed by Groww ({why}) at ₹{fill:.2f}.", "info")
            return
        # the desk decided to exit (early exit, square-off, candle exit, target/stop seen first by the desk)
        if L.get("oco_id"):
            try:
                await oco_cancel(L["oco_id"])
            except LiveError:
                pass  # already triggered or done
        n = await held(L["symbol"])
        if n <= 0:
            fill = await last_sell(L["symbol"], L.get("filled_at", 0)) or p.get("exit_premium")
            L.update(state="closed", exit_fill=fill, exit_by="groww_oco")
            _close_paper(p, fill, p.get("exit_reason") or "closed at Groww", t)
            return
        o = await place(L["symbol"], min(n, L["qty"]), "SELL", f"D{p['id'][:8]}X{L.get('exit_tries', 0) + 1}")
        L.update(state="exit_sent", exit_oid=o.get("groww_order_id"), exit_sent=t, exit_tries=L.get("exit_tries", 0) + 1)
        _save(p, live=L)
        alert(f"🔴 LIVE SELL sent: {L['symbol']} × {min(n, L['qty'])} ({p.get('exit_reason')}).", "info")
        return
    if st == "exit_sent":
        d = await detail(L["exit_oid"])
        if d.get("order_status") in DONE and d.get("average_fill_price"):
            fill = float(d["average_fill_price"])
            L.update(state="closed", exit_fill=fill, exit_by="desk")
            _close_paper(p, fill, p.get("exit_reason") or "exit", t)
            alert(f"LIVE trade closed: sold at ₹{fill:.2f} ({p.get('exit_reason')}).", "info")
        elif d.get("order_status") in DEAD:
            if L.get("exit_tries", 1) < 3:
                L["state"] = "protected"   # try again (held() is checked first)
                L.pop("oco_id", None)
                alert(f"Groww {d.get('order_status')} the live SELL for {p['contract']} ({d.get('remark') or ''}). Retrying.", "warn")
            else:
                L["state"] = "exit_failed"
                alert(f"⚠ CLOSE {L['symbol']} YOURSELF in the Groww app: the desk's SELL was rejected 3 times "
                      f"({d.get('remark') or d.get('order_status')}).")
            _save(p, live=L)


def view(desk=None) -> dict:
    c, sw = creds(), switch()
    now = time.time()
    trades = [{"contract": p["contract"], **{k: p["live"].get(k) for k in ("state", "symbol", "qty", "fill", "exit_fill", "why")},
               "status": p["status"]} for p in (desk.positions if desk else []) if p.get("live")
              and datetime.fromtimestamp(p.get("opened", 0), IST).date() == datetime.now(IST).date()]
    return {"configured": configured(), "on": bool(sw.get("on")), "since": sw.get("since"), "off_why": sw.get("why"),
            "ip_confirmed": c.get("ip_confirmed"), "account": account_view(),
            "ip_registered": c.get("ip"), "ip_now": STATE["ip_now"], "ip_ok": STATE["ip_ok"],
            "alerts": [a for a in STATE["alerts"] if now - a["t"] < 6 * 3600][-8:],
            "needs_action": [tr for tr in trades if tr["state"] == "exit_failed"], "trades": trades,
            "last_error": STATE["last_error"]}
