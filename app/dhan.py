"""Dhan (DhanHQ API v2) as the desk's second broker (user, 2026-12-14). Research and endpoint list: docs/DHAN.md.

Two parts, both behind the broker drop-down (app/broker.py):

  DATA   DhanData.call_tool answers the SAME four Groww MCP tools the desk already calls
         (fetch_historical_candle_data, get_open_interest_analysis, get_greeks_for_fno_contract, get_ltp) with Groww's
         payload shapes, built from Dhan's REST data APIs (charts/intraday, optionchain, marketfeed). So GrowwFeed, the
         catch-up replay, sleep gaps, the premium pulse and the 2-s price refresh run unchanged on Dhan data.
         Contract names stay Groww-style (NIFTY26D2226000CE); they map to Dhan security ids through Dhan's instrument list.
  ORDERS place / super_buy / detail / protect / modify_target / cancel_exits / held / last_sell / account, used by
         app/live.py's mirror when the desk's broker is Dhan: Super Order (BUY MARKET + target + stop legs held by Dhan),
         legs moved to the real fill, target leg raised by the in-trade rule, desk exits cancel the legs and SELL only
         what Dhan's positions say is held.

Login: .secrets/dhan.json {client_id, access_token, token_exp, pin?, totp_secret?, ip, ip_confirmed} (chmod 600). A
pasted 24-h token is renewed with RenewToken while it is still valid; with PIN + TOTP secret saved the desk makes a new
token by itself (auth.dhan.co generateAccessToken). Claude never enters these and never runs this against api.dhan.co:
tests point DHAN_BASE / DHAN_AUTH_BASE / DHAN_INSTRUMENTS_URL at a fake server (tests/fake_dhan.py).
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import io
import json
import os
import time
from datetime import date, datetime, timedelta

import httpx

from . import instrument as inst
from .indicators import IST
from .mcp_client import MCPError
from .paths import SECRETS

BASE = os.environ.get("DHAN_BASE", "https://api.dhan.co/v2").rstrip("/")          # tests: a fake server
AUTH_BASE = os.environ.get("DHAN_AUTH_BASE", "https://auth.dhan.co").rstrip("/")
INSTRUMENTS_URL = os.environ.get("DHAN_INSTRUMENTS_URL", "https://images.dhan.co/api-data/api-scrip-master-detailed.csv")
CRED = SECRETS / "dhan.json"
INSTR_DIR = inst.CSV_DIR / "dhan"      # own folder: Groww's daily CSV clean-up only touches data/instruments/*.csv
PRODUCT = "INTRADAY"                   # Dhan squares an INTRADAY position off itself if the desk can't (no overnight risk)
FNO_SEG = {"NSE": "NSE_FNO", "BSE": "BSE_FNO", "MCX": "MCX_COMM"}
AUTH_CODES = ("DH-901", "807", "808", "809")


class DhanError(MCPError):
    """A Dhan API error. Subclass of MCPError so the desk's data loop treats it like a Groww data error."""

    def __init__(self, msg: str, code: str = ""):
        super().__init__(msg)
        self.code = code


# ── credentials ─────────────────────────────────────────────────────────────────────────────────────────────────
def creds() -> dict:
    try:
        return json.loads(CRED.read_text())
    except (OSError, ValueError):
        return {}


def _write(c: dict) -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    tmp = CRED.with_suffix(".tmp")
    tmp.write_text(json.dumps(c))
    tmp.chmod(0o600)
    tmp.replace(CRED)


def _jwt_exp(tok: str) -> float | None:
    try:
        part = tok.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("exp"))
    except (IndexError, ValueError, TypeError):
        return None


def _exp_of(tok: str, expiry_time: str | None = None) -> float:
    e = _jwt_exp(tok)
    if e:
        return e
    try:
        return datetime.fromisoformat(str(expiry_time)[:19]).replace(tzinfo=IST).timestamp()
    except (TypeError, ValueError):
        return time.time() + 24 * 3600   # Dhan's tokens last 24 h


def save_creds(client_id: str | None = None, access_token: str | None = None, pin: str | None = None,
               totp_secret: str | None = None, ip: str | None = None) -> None:
    """Only non-empty fields change (an empty box on the Live page keeps what's saved)."""
    c = creds()
    if client_id:
        c["client_id"] = client_id.strip()
    if access_token:
        tok = access_token.strip()
        c.update(access_token=tok, token_exp=_exp_of(tok), token_saved=time.time())
    if pin:
        c["pin"] = pin.strip()
    if totp_secret:
        c["totp_secret"] = totp_secret.replace(" ", "").strip().upper()
    if ip is not None:
        c["ip"] = ip.strip()
    _write(c)


def configured() -> bool:
    c = creds()
    return bool(c.get("client_id") and (c.get("access_token") or (c.get("pin") and c.get("totp_secret"))))


def token_valid() -> bool:
    c = creds()
    return bool(c.get("access_token") and c.get("token_exp", 0) - 60 > time.time())


def auto_login() -> bool:
    c = creds()
    return bool(c.get("pin") and c.get("totp_secret"))


def ready() -> tuple[bool, str]:
    c = creds()
    if not c.get("client_id"):
        return False, "Dhan not connected: save your Dhan Client ID and access token on the Live page"
    if token_valid() or auto_login():
        return True, ""
    return False, "Dhan access token expired: paste a new one on the Live page (or save PIN + TOTP secret there)"


def status() -> dict:
    c = creds()
    return {"configured": configured(), "client_id": bool(c.get("client_id")), "token": bool(c.get("access_token")),
            "token_valid": token_valid(), "token_exp": c.get("token_exp"), "auto_login": auto_login()}


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
_cl: dict = {"loop": None, "c": None}
_pace: dict = {}
GAP = {"quote": 1.05, "chain": 3.05, "data": 0.22, "order": 0.11, "other": 0.06}   # Dhan rate limits (docs/DHAN.md)


def _client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    if _cl["loop"] is not loop:
        _cl.update(loop=loop, c=httpx.AsyncClient(timeout=15))
        _pace.clear()
    return _cl["c"]


async def _wait(bucket: str) -> None:
    lock, last = _pace.setdefault(bucket, (asyncio.Lock(), [0.0]))
    async with lock:
        gap = GAP.get(bucket, 0.06) - (time.time() - last[0])
        if gap > 0:
            await asyncio.sleep(gap)
        last[0] = time.time()


def _json(r: httpx.Response):
    try:
        return r.json()
    except ValueError:
        return {"errorCode": f"HTTP {r.status_code}", "errorMessage": r.text[:200]}


def _fail(r: httpx.Response, d) -> tuple[str, str] | None:
    if isinstance(d, dict):
        rem = d.get("remarks") if isinstance(d.get("remarks"), dict) else {}
        code = str(d.get("errorCode") or rem.get("error_code") or "")
        msg = str(d.get("errorMessage") or rem.get("error_message") or d.get("message") or "")
        if code or r.status_code >= 400 or str(d.get("status", "")).lower() in ("failure", "failed", "error"):
            return code or f"HTTP {r.status_code}", msg or (str(d.get("remarks") or "") if not rem else "") or r.text[:160]
    elif r.status_code >= 400:
        return f"HTTP {r.status_code}", r.text[:160]
    return None


async def _renew(c: dict) -> bool:
    try:
        r = await _client().get(f"{BASE}/RenewToken", headers={"access-token": c["access_token"], "dhanClientId": c["client_id"]})
        d = _json(r)
        if r.status_code < 400 and isinstance(d, dict) and d.get("accessToken"):
            c.update(access_token=d["accessToken"], token_exp=_exp_of(d["accessToken"], d.get("expiryTime")), renewed=time.time())
            _write(c)
            return True
    except httpx.HTTPError:
        pass
    return False


async def _generate(c: dict) -> str:
    from .live import totp   # RFC 6238, the same code Groww's TOTP login uses
    if time.time() - c.get("generated", 0) < 125:   # Dhan: at most one new token every 2 minutes
        raise DhanError("Dhan login: a new token was made less than 2 minutes ago; try again shortly", "DH-901")
    c["generated"] = time.time()
    _write(c)
    r = await _client().post(f"{AUTH_BASE}/app/generateAccessToken",
                             params={"dhanClientId": c["client_id"], "pin": c["pin"], "totp": totp(c["totp_secret"])},
                             headers={"Accept": "application/json"})
    d = _json(r)
    tok = d.get("accessToken") if isinstance(d, dict) else None
    if not tok:
        f = _fail(r, d) or ("", "no token in the answer")
        raise DhanError(f"Dhan login failed: {f[0]} {f[1]}".strip(), f[0])
    c.update(access_token=tok, token_exp=_exp_of(tok, d.get("expiryTime")), token_saved=time.time())
    _write(c)
    return tok


async def token(force: bool = False) -> str:
    """A working access token: the saved one (renewed when < 3 h is left), else a new one from PIN + TOTP."""
    c = creds()
    if not c.get("client_id"):
        raise DhanError("Dhan Client ID not saved (Live page)", "DH-901")
    now = time.time()
    if not force and c.get("access_token") and c.get("token_exp", 0) - 60 > now:
        if c["token_exp"] - now < 3 * 3600 and now - c.get("renew_tried", 0) > 900:
            c["renew_tried"] = now
            _write(c)
            await _renew(c)
        return creds()["access_token"]
    if auto_login():
        return await _generate(c)
    if force and c.get("access_token") and c.get("token_exp", 0) - 60 > now:
        return c["access_token"]
    raise DhanError("Dhan access token expired: paste a new one on the Live page (web.dhan.co → Profile → "
                    "Trading & Data APIs → Generate Access Token), or save PIN + TOTP secret for automatic login", "DH-901")


async def call(method: str, path: str, body=None, bucket: str = "other"):
    for attempt in (0, 1):
        tok = await token(force=attempt == 1)
        await _wait(bucket)
        hdr = {"access-token": tok, "client-id": creds().get("client_id", ""), "Accept": "application/json",
               "Content-Type": "application/json"}
        r = await _client().request(method, f"{BASE}{path}", json=body, headers=hdr)
        d = _json(r) if r.content else {}
        f = _fail(r, d)
        if f and attempt == 0 and (f[0] in AUTH_CODES or r.status_code == 401) and auto_login():
            continue   # token expired: log in again once
        if f:
            raise DhanError(f"Dhan {f[0]}: {f[1]}".strip(), f[0])
        return d
    raise DhanError("Dhan login failed", "DH-901")


# ── instrument list: Dhan security ids ↔ the desk's contract names ─────────────────────────────────────────────
_I: dict = {"day": None, "index": None, "opt": {}, "by_sym": {}, "by_desk": {}, "fut": [], "lot": None}


def _today() -> str:
    return str(datetime.now(IST).date())


def _parse(text: str) -> None:
    exch, short = inst.I.get("exchange", "NSE"), inst.SHORT
    opt, by_sym, by_desk, fut, index, lot = {}, {}, {}, [], None, None
    for x in csv.DictReader(io.StringIO(text)):
        if x.get("EXCH_ID") != exch or x.get("UNDERLYING_SYMBOL") != short:
            continue
        kind = x.get("INSTRUMENT")
        if kind == "INDEX":
            index = x["SECURITY_ID"]
        elif kind in ("FUTIDX", "FUTCOM"):
            fut.append((x["SM_EXPIRY_DATE"][:10], x["SECURITY_ID"]))
        elif kind in ("OPTIDX", "OPTFUT") and x.get("OPTION_TYPE") in ("CE", "PE"):
            e, k, sd = x["SM_EXPIRY_DATE"][:10], round(float(x["STRIKE_PRICE"] or 0), 2), x["OPTION_TYPE"]
            row = {"sid": x["SECURITY_ID"], "sym": x.get("SYMBOL_NAME") or x["SECURITY_ID"], "lot": int(float(x["LOT_SIZE"] or 0)),
                   "exp": e, "strike": k, "side": sd}
            opt[(e, k, sd)] = row
            by_sym[row["sym"]] = row
            by_desk[inst.contract_symbol(date.fromisoformat(e), k, sd)] = row
            lot = lot or row["lot"]
    _I.update(day=_today(), index=index, opt=opt, by_sym=by_sym, by_desk=by_desk, fut=sorted(fut), lot=lot)


async def ensure_instruments() -> None:
    if _I["day"] == _today():
        return
    INSTR_DIR.mkdir(parents=True, exist_ok=True)
    tag = hashlib.sha1(INSTRUMENTS_URL.encode()).hexdigest()[:8]   # a test server's list never mixes with Dhan's real one
    f = INSTR_DIR / f"{_today()}-{tag}.csv"
    if not f.exists():
        r = await _client().get(INSTRUMENTS_URL, timeout=120)
        r.raise_for_status()
        keep = {"INDEX", "OPTIDX", "FUTIDX", "OPTFUT", "FUTCOM"}

        def shrink(text: str) -> str:   # 38 MB → only index rows, index futures and options
            lines = text.splitlines()
            head = lines[0].split(",")
            k = head.index("INSTRUMENT") if "INSTRUMENT" in head else 4
            return "\n".join([lines[0]] + [ln for ln in lines[1:] if len(p := ln.split(",")) > k and p[k] in keep]) + "\n"
        small = await asyncio.to_thread(shrink, r.text)
        tmp = f.with_suffix(".part")
        tmp.write_text(small)
        tmp.replace(f)
        for old in INSTR_DIR.glob(f"*-{tag}.csv"):
            if old != f:
                old.unlink(missing_ok=True)
    text = f.read_text()
    await asyncio.to_thread(_parse, text)
    if not _I["index"]:
        raise DhanError(f"{inst.NAME} index not found in Dhan's instrument list", "DH-907")


def seg() -> str:
    return FNO_SEG.get(inst.I.get("exchange", "NSE"), "NSE_FNO")


def lot_size() -> int | None:
    return _I["lot"]


def option_row(desk_sym: str) -> dict | None:
    return _I["by_desk"].get(desk_sym) or _I["by_sym"].get(desk_sym)


def near_future() -> str | None:
    today = _today()
    return next((sid for e, sid in _I["fut"] if e >= today), None)


# ── DATA: Groww's tools answered from Dhan ──────────────────────────────────────────────────────────────────────
def _wrap(result) -> dict:
    return {"result": result, "result_timestamp": datetime.now(IST).strftime("%Y-%m-%d %A %I:%M:%S %p IST")}


class DhanData:
    """call_tool(name, args) with Groww's tool names and answers, from Dhan's REST data APIs."""
    name = "dhan"

    def __init__(self):
        self._exp: dict = {"day": None, "list": []}
        self._chain: dict = {"exp": None, "t": 0.0, "data": None}

    async def call_tool(self, name: str, args: dict):
        if inst.MCX:
            raise DhanError(f"{inst.NAME} is not supported on Dhan in this desk yet (NSE/BSE index options only)", "DH-907")
        await ensure_instruments()
        fn = getattr(self, "_t_" + name, None)
        if not fn:
            raise DhanError(f"{name}: not available on Dhan", "DH-905")
        return _wrap(await fn(dict(args or {})))

    # candles ------------------------------------------------------------------------------------------------------
    async def _t_fetch_historical_candle_data(self, a: dict) -> dict:
        name = str(a.get("company_name") or "")
        if str(a.get("segment", "")).upper() == "INDEX":
            sid, exch, kind = _I["index"], "IDX_I", "INDEX"
        elif "fut" in name.lower():
            sid, exch, kind = near_future(), seg(), "FUTIDX"
        else:
            row = option_row(name)
            sid, exch, kind = (row or {}).get("sid"), seg(), "OPTIDX"
        if not sid:
            raise DhanError(f"{name}: not in Dhan's instrument list", "DH-907")
        iv = str(int(a.get("interval_in_minutes") or 5))
        if iv not in ("1", "5", "15", "25", "60"):
            raise DhanError(f"Dhan has no {iv}-minute candles", "DH-905")
        today = datetime.now(IST).date()
        if a.get("start_date"):
            d0 = date.fromisoformat(str(a["start_date"])[:10])
            d1 = date.fromisoformat(str(a.get("end_date") or a["start_date"])[:10]) + timedelta(days=1)
        else:
            d0, d1 = today - timedelta(days=int(a.get("last_n_days") or 5)), today + timedelta(days=1)
        d = await call("POST", "/charts/intraday", {"securityId": str(sid), "exchangeSegment": exch, "instrument": kind,
                                                    "interval": iv, "oi": "false", "fromDate": d0.isoformat(),
                                                    "toDate": d1.isoformat()}, bucket="data")
        ts = d.get("timestamp") or []
        rows = [{"timestamp": int(t), "open": d["open"][i], "high": d["high"][i], "low": d["low"][i], "close": d["close"][i],
                 "volume": None if kind == "INDEX" else (d.get("volume") or [None] * len(ts))[i]} for i, t in enumerate(ts)]
        return {"coverage": {"requested": f"{d0}…{d1}", "complete": True}, "summary": {"candle_count": len(rows)}, "candles": rows}

    # option chain ---------------------------------------------------------------------------------------------------
    async def _expiry(self) -> str:
        if self._exp["day"] != _today() or not self._exp["list"]:
            d = await call("POST", "/optionchain/expirylist", {"UnderlyingScrip": int(_I["index"]), "UnderlyingSeg": "IDX_I"},
                           bucket="other")
            self._exp.update(day=_today(), list=sorted(str(x)[:10] for x in (d.get("data") or [])))
        exp = next((e for e in self._exp["list"] if e >= _today()), None)
        if not exp:
            raise DhanError(f"Dhan has no {inst.NAME} option expiry", "DH-907")
        return exp

    async def chain(self, max_age: float = 4.0) -> tuple[str, float, dict]:
        """(expiry, spot, {strike: {CE: leg, PE: leg}}) from one /optionchain call, reused for max_age seconds."""
        exp = await self._expiry()
        c = self._chain
        if c["exp"] != exp or time.time() - c["t"] > max_age or not c["data"]:
            d = (await call("POST", "/optionchain", {"UnderlyingScrip": int(_I["index"]), "UnderlyingSeg": "IDX_I",
                                                     "Expiry": exp}, bucket="chain")).get("data") or {}
            rows = {}
            for k, v in (d.get("oc") or {}).items():
                rows[int(round(float(k)))] = {"CE": v.get("ce") or {}, "PE": v.get("pe") or {}}
            c.update(exp=exp, t=time.time(), data={"spot": float(d.get("last_price") or 0), "rows": rows})
        return exp, c["data"]["spot"], c["data"]["rows"]

    async def _t_get_open_interest_analysis(self, a: dict) -> dict:
        exp, spot, rows = await self.chain()
        if not rows or not spot:
            raise DhanError("Dhan option chain is empty (before 9:15?)", "DH-907")
        step = inst.I.get("strike_step", 50)
        atm = int(round(spot / step) * step)
        strikes = sorted(k for k in rows if abs(k - atm) <= 10 * step)
        tc = sum(float(r["CE"].get("oi") or 0) for r in rows.values())
        tp = sum(float(r["PE"].get("oi") or 0) for r in rows.values())
        pcr = tp / tc if tc else None
        return {"symbol": inst.SHORT, "meta": {"symbol": inst.SHORT, "spot_price": round(spot, 2), "api_pcr": pcr, "lot_size": lot_size()},
                "metrics": {"pcr": pcr, "atm_strike": float(atm), "lot_size": lot_size(), "total_call_oi": tc, "total_put_oi": tp},
                "charts": [{"chart": {"xAxis": {"categories": [str(k) for k in strikes]},
                                      "series": [{"name": "Call OI", "data": [{"y": rows[k]["CE"].get("oi") or 0} for k in strikes]},
                                                 {"name": "Put OI", "data": [{"y": rows[k]["PE"].get("oi") or 0} for k in strikes]}]}}],
                "note": f"Expiry: {exp} ({inst.I.get('exchange', 'NSE')}) | Source: Dhan option chain"}

    async def _t_get_greeks_for_fno_contract(self, a: dict) -> dict:
        exp, spot, rows = await self.chain()
        out = []
        for q in a.get("search_queries") or []:
            row = option_row(str(q))
            if not row or row["exp"] != exp:
                continue
            leg = (rows.get(int(row["strike"])) or {}).get(row["side"]) or {}
            g = leg.get("greeks") or {}
            if not leg:
                continue
            out.append({"symbol": inst.SHORT, "growwContractId": str(q), "expiryDate": exp, "optionType": row["side"],
                        "strikePrice": float(row["strike"]), "delta": g.get("delta"), "gamma": g.get("gamma"),
                        "theta": g.get("theta"), "vega": g.get("vega"), "iv": leg.get("implied_volatility")})
        return {"fno_contract_greeks": out}

    async def _t_get_ltp(self, a: dict) -> dict:
        sp = inst.I.get("spot") or {}
        qs = [str(q) for q in (a.get("search_queries") or [])]
        res: dict = {}
        if a.get("query_type") == "index" or (sp.get("query") and sp.get("query") in qs):
            d = await call("POST", "/marketfeed/ltp", {"IDX_I": [int(_I["index"])]}, bucket="quote")
            q = ((d.get("data") or {}).get("IDX_I") or {}).get(str(_I["index"])) or {}
            if q.get("last_price") is not None:
                res[f"{inst.I.get('exchange', 'NSE')}_{sp.get('symbol', inst.SHORT)}"] = {"symbol": sp.get("symbol", inst.SHORT),
                                                                                           "ltp": float(q["last_price"])}
            return {"ltp_results": res}
        want = {q: option_row(q) for q in qs}
        want = {q: r for q, r in want.items() if r}
        if not want:
            return {"ltp_results": res}
        c = self._chain
        if c["data"] and time.time() - c["t"] < 3 and all(r["exp"] == c["exp"] for r in want.values()):
            for q, r in want.items():   # the chain we just read has every strike's price, volume and OI
                leg = (c["data"]["rows"].get(int(r["strike"])) or {}).get(r["side"]) or {}
                if leg.get("last_price") is not None:
                    res[q] = {"symbol": q, "ltp": leg["last_price"], "volume": leg.get("volume"), "open_interest": leg.get("oi")}
            return {"ltp_results": res}
        d = await call("POST", "/marketfeed/quote", {seg(): [int(r["sid"]) for r in want.values()]}, bucket="quote")
        got = (d.get("data") or {}).get(seg()) or {}
        for q, r in want.items():
            v = got.get(str(r["sid"])) or {}
            if v.get("last_price") is not None:
                res[q] = {"symbol": q, "ltp": v["last_price"], "volume": v.get("volume"), "open_interest": v.get("oi")}
        return {"ltp_results": res}


# ── ORDERS (used by app/live.py when the broker is Dhan) ────────────────────────────────────────────────────────
def _px(x: float) -> float:
    return max(0.05, round(round(float(x) / 0.05) * 0.05, 2))


async def contract(p: dict) -> tuple[str, int]:
    """(Dhan trading symbol, lot size) of a paper trade's contract."""
    await ensure_instruments()
    row = option_row(p.get("trading_symbol") or "")
    if not row:
        raise DhanError(f"{p.get('contract')} not found in Dhan's instrument list", "DH-907")
    return row["sym"], row["lot"]


def _sid(sym: str) -> str:
    row = _I["by_sym"].get(sym) or option_row(sym)
    if not row:
        raise DhanError(f"{sym} not found in Dhan's instrument list", "DH-907")
    return str(row["sid"])


async def place(sym: str, qty: int, side: str, ref: str) -> dict:
    d = await call("POST", "/orders", {"dhanClientId": creds().get("client_id"), "correlationId": ref[:30],
                                       "transactionType": side, "exchangeSegment": seg(), "productType": PRODUCT,
                                       "orderType": "MARKET", "validity": "DAY", "securityId": _sid(sym),
                                       "quantity": int(qty), "price": 0}, bucket="order")
    return {"order_id": d.get("orderId"), "order_status": d.get("orderStatus")}


async def super_buy(sym: str, qty: int, target: float, stop: float, ref: str) -> dict:
    """Entry + broker-held target and stop in ONE Dhan Super Order (BUY MARKET)."""
    d = await call("POST", "/super/orders", {"dhanClientId": creds().get("client_id"), "correlationId": ref[:30],
                                             "transactionType": "BUY", "exchangeSegment": seg(), "productType": PRODUCT,
                                             "orderType": "MARKET", "securityId": _sid(sym), "quantity": int(qty), "price": 0,
                                             "targetPrice": _px(target), "stopLossPrice": _px(stop), "trailingJump": 0},
                   bucket="order")
    return {"order_id": d.get("orderId"), "order_status": d.get("orderStatus")}


STATUS = {"TRADED": "EXECUTED", "CLOSED": "EXECUTED", "TRIGGERED": "EXECUTED", "REJECTED": "REJECTED",
          "CANCELLED": "CANCELLED", "EXPIRED": "FAILED"}


def _norm(o: dict) -> dict:
    st = str(o.get("orderStatus") or "")
    qty, filled = int(o.get("quantity") or 0), int(o.get("filledQty") or 0)
    if st == "PART_TRADED" and qty and filled >= qty:
        st = "TRADED"
    return {"order_status": STATUS.get(st, st), "dhan_status": st, "average_fill_price": o.get("averageTradedPrice") or None,
            "filled": filled, "remark": o.get("omsErrorDescription") or ""}


async def detail(oid: str) -> dict:
    """A Super Order's entry (from the super order book) or a plain order (GET /orders/{id}), in the words live.py uses."""
    book = await call("GET", "/super/orders")
    hit = next((o for o in (book if isinstance(book, list) else book.get("data") or []) if str(o.get("orderId")) == str(oid)), None)
    if hit:
        return _norm(hit)
    d = await call("GET", f"/orders/{oid}")
    return _norm(d[0] if isinstance(d, list) and d else d if isinstance(d, dict) else {})


async def _leg(oid: str, leg: str, **px) -> None:
    body = {"dhanClientId": creds().get("client_id"), "orderId": str(oid), "legName": leg,
            "orderType": "LIMIT" if leg == "TARGET_LEG" else "MARKET"}
    if "target" in px:
        body["targetPrice"] = _px(px["target"])
    if "stop" in px:
        body.update(stopLossPrice=_px(px["stop"]), trailingJump=0)
    await call("PUT", f"/super/orders/{oid}", body, bucket="order")


async def protect(oid: str, target: float, stop: float) -> dict:
    """After the fill: move the Super Order's target and stop legs to the fill-shifted prices (Groww: OCO placed)."""
    await _leg(oid, "TARGET_LEG", target=target)
    await _leg(oid, "STOP_LOSS_LEG", stop=stop)
    return {"smart_order_id": str(oid)}


async def modify_target(oid: str, target: float) -> None:
    await _leg(oid, "TARGET_LEG", target=target)


async def cancel_exits(oid: str) -> None:
    """Cancel the target and stop legs (each may already be gone: triggered or cancelled with the other)."""
    errs = []
    for leg in ("TARGET_LEG", "STOP_LOSS_LEG"):
        try:
            await call("DELETE", f"/super/orders/{oid}/{leg}", bucket="order")
        except DhanError as e:
            errs.append(str(e))
    if len(errs) == 2:
        raise DhanError("; ".join(errs))


async def held(sym: str) -> int:
    """Quantity still held at Dhan for this contract (net of today's position)."""
    sid = _sid(sym)
    d = await call("GET", "/positions")
    rows = d if isinstance(d, list) else d.get("data") or []
    return int(sum(float(p.get("netQty") or 0) for p in rows if str(p.get("securityId")) == sid))


async def last_sell(sym: str, after: float) -> float | None:
    sid = _sid(sym)
    d = await call("GET", "/orders")
    rows = d if isinstance(d, list) else d.get("data") or []
    done = [o for o in rows if str(o.get("securityId")) == sid and o.get("transactionType") == "SELL"
            and o.get("orderStatus") == "TRADED" and o.get("averageTradedPrice")]
    done.sort(key=lambda o: str(o.get("updateTime") or o.get("exchangeTime") or ""))
    return float(done[-1]["averageTradedPrice"]) if done else None


SEG_WORD = {"FNO": "Derivative", "COMMODITY": "Commodity", "CASH": "Equity"}


async def account() -> tuple[dict, float | None, str, str | None]:
    """(profile summary, balance, balance kind, balance error) for live.account_check. Read-only."""
    prof = await call("GET", "/profile")
    raw = prof.get("activeSegment") if isinstance(prof, dict) else None
    segs = [s.strip() for s in str(raw).replace(";", ",").split(",") if s.strip()] if raw else None
    bal, err = None, None
    try:
        f = await call("GET", "/fundlimit")
        v = f.get("availabelBalance", f.get("availableBalance"))
        bal = float(v) if v is not None else None
    except DhanError as e:
        err = str(e)[:160]
    return {"segments": segs, "data_plan": prof.get("dataPlan"), "data_validity": prof.get("dataValidity"),
            "token_validity": prof.get("tokenValidity")}, bal, "Dhan available balance", err
