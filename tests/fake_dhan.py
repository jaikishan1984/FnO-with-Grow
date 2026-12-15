"""A fake Dhan server (DhanHQ API v2 shapes from docs/DHAN.md) for testing the desk's Dhan code. NEVER the real Dhan.

Serves:  /v2/... (data, orders, positions, funds, profile, RenewToken), /auth/app/generateAccessToken,
         /instruments.csv (a small Dhan-style instrument list), /ip (the "internet IP"), /test/... (test controls).
Prices:  a deterministic NIFTY random walk around 25,900 for every minute of the day; options priced by Black-Scholes.
Orders:  a Super Order's entry fills at once (LTP + 0.50); its target/stop legs stay PENDING until /test/hit/{id}.
         A SELL that would make the position negative is REJECTED (so the test catches an accidental short).

Run alone:  .venv/bin/python -m tests.fake_dhan 8765     (then DHAN_BASE=http://127.0.0.1:8765/v2 …)
"""
from __future__ import annotations

import base64
import json
import math
import random
import sys
import time
from datetime import date, datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.groww_data import _bs
from app.indicators import IST

app = FastAPI()
CLIENT, PIN, IP = "1000000001", "123456", "203.0.113.7"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
ST: dict = {"tokens": set(), "orders": {}, "supers": {}, "pos": {}, "seq": 1000, "ip_reject": False, "calls": [],
            "balance": 25000.0, "segments": "Equity, Derivative, Currency, Commodity"}


def jwt(exp: float) -> str:
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{b({'typ': 'JWT', 'alg': 'HS512'})}.{b({'iss': 'dhan', 'exp': int(exp), 'n': random.random()})}.sig"


def new_token(hours: float = 24) -> str:
    t = jwt(time.time() + hours * 3600)
    ST["tokens"].add(t)
    return t


# ── market ──────────────────────────────────────────────────────────────────────────────────────────────────────
def expiry(d: date | None = None) -> date:
    d = d or datetime.now(IST).date()
    while d.weekday() != 1:   # NIFTY weekly expiry: Tuesday
        d += timedelta(days=1)
    return d


def fut_expiry() -> date:
    d = expiry()
    while (d + timedelta(days=7)).month == d.month:
        d += timedelta(days=7)
    return d


STRIKES = list(range(24900, 26950, 50))
SIDS: dict = {}           # sid → (kind, strike, side)
for i, k in enumerate(STRIKES):
    SIDS[str(40000 + 2 * i)] = ("OPT", k, "CE")
    SIDS[str(40001 + 2 * i)] = ("OPT", k, "PE")
SIDS["58875"] = ("FUT", None, None)
SIDS["13"] = ("IDX", None, None)


def spot_at(ts: float) -> float:
    """Deterministic NIFTY path: one step per minute, seeded by the day."""
    n = datetime.fromtimestamp(ts, IST)
    rnd = random.Random(n.strftime("%Y%m%d"))
    p = 25900.0
    for _ in range(max(0, min(375, (n.hour * 60 + n.minute) - (9 * 60 + 15)))):
        p += rnd.gauss(0.6, 6.0)
    return round(p, 2)


def opt_price(k: int, side: str, ts: float) -> dict:
    e = expiry()
    yrs = max(datetime(e.year, e.month, e.day, 15, 30, tzinfo=IST).timestamp() - ts, 300) / (365 * 86400)
    iv = 0.14 + 0.0001 * abs(k - spot_at(ts)) / 10
    g = _bs(spot_at(ts), k, yrs, iv, side)
    return {**g, "iv": iv * 100}


def price(sid: str, ts: float) -> float:
    kind, k, sd = SIDS[sid]
    if kind == "OPT":
        return round(opt_price(k, sd, ts)["price"], 2)
    return round(spot_at(ts) + (35 if kind == "FUT" else 0), 2)


def err(code: str, msg: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"errorType": "Error", "errorCode": code, "errorMessage": msg}, status)


def auth(req: Request) -> JSONResponse | None:
    ST["calls"].append(f"{req.method} {req.url.path}")
    tok = req.headers.get("access-token", "")
    if tok not in ST["tokens"]:
        return err("DH-901", "Client ID or user generated access token is invalid or expired", 401)
    try:
        exp = json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "==")).get("exp", 0)
    except ValueError:
        exp = 0
    if exp < time.time():
        return err("DH-901", "access token expired", 401)
    return None


@app.get("/instruments.csv", response_class=PlainTextResponse)
def instruments():
    e, fe = expiry(), fut_expiry()
    rows = ["EXCH_ID,SEGMENT,SECURITY_ID,ISIN,INSTRUMENT,UNDERLYING_SECURITY_ID,UNDERLYING_SYMBOL,SYMBOL_NAME,DISPLAY_NAME,"
            "INSTRUMENT_TYPE,SERIES,LOT_SIZE,SM_EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE,TICK_SIZE,EXPIRY_FLAG",
            "NSE,I,13,NA,INDEX,13,NIFTY,NIFTY,Nifty 50,INDEX,NA,1.0,0001-01-01,,XX,0.0500,N",
            "NSE,E,2885,INE002A01018,EQUITY,,RELIANCE,RELIANCE,Reliance,ES,EQ,1.0,0001-01-01,,XX,0.1000,N",
            f"NSE,D,58875,NA,FUTIDX,26000,NIFTY,NIFTY-{fe:%b%Y}-FUT,NIFTY {fe:%b} FUT,FUT,NA,65.0,{fe},-0.01000,XX,10.0000,M"]
    for sid, (kind, k, sd) in SIDS.items():
        if kind == "OPT":
            rows.append(f"NSE,D,{sid},NA,OPTIDX,26000,NIFTY,NIFTY-{e:%b%Y}-{k}-{sd},NIFTY {e:%d %b} {k} {'CALL' if sd == 'CE' else 'PUT'},"
                        f"OP,NA,65.0,{e},{k}.00000,{sd},5.0000,W")
            rows.append(f"NSE,D,{int(sid) + 90000},NA,OPTIDX,26009,BANKNIFTY,BANKNIFTY-{e:%b%Y}-{k * 2}-{sd},x,OP,NA,30.0,{e},"
                        f"{k * 2}.00000,{sd},5.0000,M")
    return "\n".join(rows) + "\n"


@app.get("/ip", response_class=PlainTextResponse)
def ip():
    return IP


# ── auth ────────────────────────────────────────────────────────────────────────────────────────────────────────
@app.post("/auth/app/generateAccessToken")
def generate(dhanClientId: str, pin: str, totp: str):
    from app.live import totp as code
    ST["calls"].append("POST generateAccessToken")
    if dhanClientId != CLIENT or pin != PIN or totp not in (code(TOTP_SECRET), code(TOTP_SECRET, time.time() - 30)):
        return err("DH-901", "Invalid PIN or TOTP")
    tok = new_token()
    return {"dhanClientId": CLIENT, "dhanClientName": "TEST USER", "dhanClientUcc": "ABCD12345E", "givenPowerOfAttorney": True,
            "accessToken": tok, "expiryTime": (datetime.now(IST) + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S.000")}


@app.get("/v2/RenewToken")
def renew(req: Request):
    if (a := auth(req)):
        return a
    tok = new_token()
    return {"dhanClientId": CLIENT, "accessToken": tok, "expiryTime": (datetime.now(IST) + timedelta(hours=24)).isoformat()}


@app.get("/v2/profile")
def profile(req: Request):
    if (a := auth(req)):
        return a
    return {"dhanClientId": CLIENT, "tokenValidity": "15/12/2026 09:00", "activeSegment": ST["segments"], "ddpi": "Active",
            "mtf": "Active", "dataPlan": "Active", "dataValidity": "2027-01-01 00:00:00.0"}


@app.get("/v2/fundlimit")
def funds(req: Request):
    if (a := auth(req)):
        return a
    return {"dhanClientId": CLIENT, "availabelBalance": ST["balance"], "sodLimit": ST["balance"], "collateralAmount": 0.0,
            "receiveableAmount": 0.0, "utilizedAmount": 0.0, "blockedPayoutAmount": 0.0, "withdrawableBalance": ST["balance"]}


# ── data ────────────────────────────────────────────────────────────────────────────────────────────────────────
@app.post("/v2/charts/intraday")
async def intraday(req: Request):
    if (a := auth(req)):
        return a
    b = await req.json()
    sid, iv = str(b["securityId"]), int(b["interval"])
    if sid not in SIDS:
        return err("DH-907", "Invalid SecurityId")
    d0, d1 = date.fromisoformat(b["fromDate"]), date.fromisoformat(b["toDate"])
    now = time.time()
    out = {k: [] for k in ("open", "high", "low", "close", "volume", "timestamp", "open_interest")}
    d = d0
    while d < d1:
        if d.weekday() < 5:
            t0 = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()
            for m in range(0, 375, iv):
                bt = t0 + m * 60
                if bt + iv * 60 > now:
                    break
                ps = [price(sid, bt + j * 60 + 59) for j in range(iv)]
                o = price(sid, bt - 1) if m else ps[0]
                out["open"].append(o)
                out["high"].append(max([o] + ps))
                out["low"].append(min([o] + ps))
                out["close"].append(ps[-1])
                out["volume"].append(0 if SIDS[sid][0] == "IDX" else 1000 * iv)
                out["timestamp"].append(int(bt))
                out["open_interest"].append(0)
        d += timedelta(days=1)
    return out


@app.post("/v2/optionchain/expirylist")
async def expirylist(req: Request):
    if (a := auth(req)):
        return a
    e = expiry()
    return {"data": [str(e), str(e + timedelta(days=7)), str(fut_expiry())], "status": "success"}


@app.post("/v2/optionchain")
async def chain(req: Request):
    if (a := auth(req)):
        return a
    b = await req.json()
    if b.get("UnderlyingScrip") != 13 or b.get("Expiry") != str(expiry()):
        return err("811", "Invalid Expiry Date")
    now, oc = time.time(), {}
    spot = spot_at(now)
    for sid, (kind, k, sd) in SIDS.items():
        if kind != "OPT":
            continue
        g = opt_price(k, sd, now)
        oi = round(5e6 * math.exp(-abs(k - spot) / 400) + 1e6)
        oc.setdefault(f"{k}.000000", {})[sd.lower()] = {
            "average_price": round(g["price"], 2), "greeks": {"delta": round(g["delta"], 4), "theta": round(g["theta"], 2),
                                                              "gamma": round(g["gamma"], 5), "vega": round(g["vega"], 3)},
            "implied_volatility": round(g["iv"], 2), "last_price": round(g["price"], 2), "oi": oi * (1.2 if sd == "PE" else 1),
            "previous_close_price": 0, "previous_oi": oi, "previous_volume": 0, "security_id": int(sid),
            "top_ask_price": round(g["price"] + 0.05, 2), "top_ask_quantity": 650, "top_bid_price": round(g["price"] - 0.05, 2),
            "top_bid_quantity": 650, "volume": 100000}
    return {"data": {"last_price": spot, "oc": oc}, "status": "success"}


async def _quote(req: Request, full: bool):
    if (a := auth(req)):
        return a
    b, now, data = await req.json(), time.time(), {}
    for segname, ids in b.items():
        for i in ids:
            if str(i) in SIDS:
                q = {"last_price": price(str(i), now)}
                if full:
                    q.update(volume=123456, oi=654321, net_change=12.5)
                data.setdefault(segname, {})[str(i)] = q
    return {"data": data, "status": "success"}


@app.post("/v2/marketfeed/ltp")
async def ltp(req: Request):
    return await _quote(req, False)


@app.post("/v2/marketfeed/quote")
async def quote(req: Request):
    return await _quote(req, True)


# ── orders ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _oid() -> str:
    ST["seq"] += 1
    return str(ST["seq"])


def _stamp() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S.%f")


def _ip_block() -> JSONResponse | None:
    if ST["ip_reject"]:
        return err("DH-906", "Static IP not whitelisted for this client. Please register your static IP.")
    return None


@app.post("/v2/super/orders")
async def super_place(req: Request):
    if (a := auth(req)) or (a := _ip_block()):
        return a
    b = await req.json()
    assert b["transactionType"] == "BUY" and b["orderType"] in ("MARKET", "LIMIT"), b
    sid, q = str(b["securityId"]), int(b["quantity"])
    fill = round(price(sid, time.time()) + 0.5, 2)
    oid = _oid()
    ST["supers"][oid] = {"dhanClientId": CLIENT, "orderId": oid, "correlationId": b.get("correlationId"), "orderStatus": "TRADED",
                         "transactionType": "BUY", "exchangeSegment": b["exchangeSegment"], "productType": b["productType"],
                         "orderType": b["orderType"], "securityId": sid, "quantity": q, "remainingQuantity": 0,
                         "averageTradedPrice": fill, "filledQty": q, "legName": "ENTRY_LEG", "trailingJump": b.get("trailingJump"),
                         "legDetails": [{"legName": "TARGET_LEG", "orderStatus": "PENDING", "price": b["targetPrice"], "quantity": q},
                                        {"legName": "STOP_LOSS_LEG", "orderStatus": "PENDING", "triggerPrice": b["stopLossPrice"],
                                         "quantity": q}], "updateTime": _stamp()}
    ST["pos"][sid] = ST["pos"].get(sid, 0) + q
    return {"orderId": oid, "orderStatus": "PENDING"}


@app.get("/v2/super/orders")
def super_list(req: Request):
    if (a := auth(req)):
        return a
    return list(ST["supers"].values())


@app.put("/v2/super/orders/{oid}")
async def super_modify(oid: str, req: Request):
    if (a := auth(req)) or (a := _ip_block()):
        return a
    b, o = await req.json(), ST["supers"].get(oid)
    if not o:
        return err("DH-906", "order not found")
    leg = next((x for x in o["legDetails"] if x["legName"] == b["legName"]), None)
    if not leg or leg["orderStatus"] != "PENDING":
        return err("DH-906", f"{b['legName']} cannot be modified")
    if b["legName"] == "TARGET_LEG":
        leg["price"] = b["targetPrice"]
    else:
        leg["triggerPrice"] = b["stopLossPrice"]
    return {"orderId": oid, "orderStatus": "TRANSIT"}


@app.delete("/v2/super/orders/{oid}/{legname}")
def super_cancel(oid: str, legname: str, req: Request):
    if (a := auth(req)) or (a := _ip_block()):
        return a
    o = ST["supers"].get(oid)
    leg = next((x for x in (o or {}).get("legDetails", []) if x["legName"] == legname), None)
    if not leg or leg["orderStatus"] != "PENDING":
        return err("DH-906", "leg not pending")
    leg["orderStatus"] = "CANCELLED"
    return {"orderId": oid, "orderStatus": "CANCELLED"}


@app.post("/v2/orders")
async def order_place(req: Request):
    if (a := auth(req)) or (a := _ip_block()):
        return a
    b = await req.json()
    sid, q, side = str(b["securityId"]), int(b["quantity"]), b["transactionType"]
    oid = _oid()
    held = ST["pos"].get(sid, 0)
    rej = side == "SELL" and q > held
    fill = round(price(sid, time.time()) - (0.5 if side == "SELL" else -0.5), 2)
    ST["orders"][oid] = {"dhanClientId": CLIENT, "orderId": oid, "correlationId": b.get("correlationId"),
                         "orderStatus": "REJECTED" if rej else "TRADED", "transactionType": side, "securityId": sid,
                         "exchangeSegment": b["exchangeSegment"], "productType": b["productType"], "orderType": b["orderType"],
                         "quantity": q, "filledQty": 0 if rej else q, "averageTradedPrice": 0 if rej else fill,
                         "omsErrorDescription": "would create a short position" if rej else "", "updateTime": _stamp()}
    if not rej:
        ST["pos"][sid] = held + (q if side == "BUY" else -q)
    return {"orderId": oid, "orderStatus": "TRANSIT"}


@app.get("/v2/orders/{oid}")
def order_get(oid: str, req: Request):
    if (a := auth(req)):
        return a
    o = ST["orders"].get(oid)
    return o if o else err("DH-906", "order not found")


@app.get("/v2/orders")
def order_book(req: Request):
    if (a := auth(req)):
        return a
    return list(ST["orders"].values())


@app.get("/v2/positions")
def positions(req: Request):
    if (a := auth(req)):
        return a
    return [{"dhanClientId": CLIENT, "securityId": sid, "tradingSymbol": sid, "exchangeSegment": "NSE_FNO", "productType": "INTRADAY",
             "positionType": "LONG" if q > 0 else "SHORT" if q < 0 else "CLOSED", "netQty": q} for sid, q in ST["pos"].items()]


# ── test controls ───────────────────────────────────────────────────────────────────────────────────────────────
@app.post("/test/hit/{oid}/{legname}")
def hit(oid: str, legname: str):
    """Dhan's target or stop leg executes: the position goes flat and a SELL appears in the order book."""
    o = ST["supers"][oid]
    leg = next(x for x in o["legDetails"] if x["legName"] == legname)
    other = next(x for x in o["legDetails"] if x["legName"] != legname)
    px = leg.get("price") or leg.get("triggerPrice")
    leg["orderStatus"], other["orderStatus"], o["orderStatus"] = "TRADED", "CANCELLED", "CLOSED"
    ST["pos"][o["securityId"]] -= o["quantity"]
    oid2 = _oid()
    ST["orders"][oid2] = {"orderId": oid2, "orderStatus": "TRADED", "transactionType": "SELL", "securityId": o["securityId"],
                          "quantity": o["quantity"], "filledQty": o["quantity"], "averageTradedPrice": px, "legName": legname,
                          "updateTime": _stamp()}
    return {"ok": True, "price": px}


@app.post("/test/set")
async def test_set(req: Request):
    ST.update(await req.json())
    return {"ok": True}


@app.get("/test/state")
def test_state():
    return {k: (sorted(v) if isinstance(v, set) else v) for k, v in ST.items() if k != "tokens"}


@app.post("/test/token")
def test_token(hours: float = 24):
    return {"token": new_token(hours)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765, log_level="warning")
