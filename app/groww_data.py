"""Groww-only market data, built on Groww's official MCP tools.

One feed class (GrowwFeed) with two backends that answer the SAME MCP tool calls with the SAME payloads:
  live   — your authorized Groww MCP server (mcp.groww.in)
  dryrun — GrowwMock: a scripted NIFTY session that answers those tools exactly like Groww does
           (shapes copied from real responses on 2026-12-07), on an accelerated clock.

Groww MCP tools used (names in config/groww_tools.yaml):
  fetch_historical_candle_data  {company_name:"Nifty 50", segment:"INDEX", interval_in_minutes, last_n_days}
      → {result:{coverage, summary, candles:[{timestamp:"2026-12-07T09:15:00", open, high, low, close, volume}]}}
  get_open_interest_analysis    {symbol:"NIFTY", expiry_date:null, view:"oi_analysis"}
      → {result:{meta:{spot_price, api_pcr, lot_size}, metrics:{pcr, atm_strike, total_call_oi, total_put_oi},
                 charts:[{chart:{xAxis:{categories:[strikes]}, series:[{name:"Call OI", data:[{y}]}, {name:"Put OI",...}]}}],
                 note:"Expiry: 2026-12-08 (NSE) | Time: 09:15 - 15:40"}}
  get_greeks_for_fno_contract   {search_queries:["NIFTY26D0825900CE", ...≤20], expiry:"2026-12-08"}
      → {result:{fno_contract_greeks:[{growwContractId, optionType, strikePrice, delta, gamma, theta, vega, iv, ...}]}}
  get_ltp                       {search_queries:["NIFTY26D0825900CE", ...≤50], segment:"FNO", query_type:"fno"}
      → {result:{ltp_results:{"NSE-NIFTY 08 Dec 25900 Call":{symbol, ltp, volume, open_interest, ...}}}}
"""
from __future__ import annotations

import math
import random
import re
import time
from datetime import date, datetime, timedelta

from .indicators import IST

TF_SECONDS = {"5m": 300, "15m": 900}


def _close() -> tuple[int, int]:
    from . import instrument as inst
    return inst.CLOSE
MONTH_CODE = {1: "1", 2: "2", 3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8", 9: "9", 10: "O", 11: "N", 12: "D"}


def is_market_open(ts: float) -> bool:
    from . import instrument as inst  # NSE/BSE 9:15–15:30; Natural Gas (MCX) 9:00–23:55 (config/instruments.yaml hours)
    n = datetime.fromtimestamp(ts, IST)
    return n.weekday() < 5 and inst.OPEN <= (n.hour, n.minute) < inst.CLOSE


def trading_symbol(expiry: date, strike: int, side: str) -> str:
    """Groww contract id, e.g. NIFTY26D0825900CE (verified against Groww's contract search); other instruments come
    from Groww's instrument list (app/instrument.py)."""
    from . import instrument as inst
    return inst.contract_symbol(expiry, strike, side)


def _unwrap(x):
    """Groww MCP results are {"result": {...}, "result_timestamp": ...}."""
    while isinstance(x, dict) and "result" in x and len(x) <= 2:
        x = x["result"]
    return x


# ── parsers ─────────────────────────────────────────────────────────────────
def parse_candles(raw) -> list[dict]:
    """Groww candles → [{t (bar start epoch s), o,h,l,c,v}]. Drops the 15:30+ closing-auction bars."""
    raw = _unwrap(raw)
    rows = raw.get("candles", []) if isinstance(raw, dict) else raw or []
    out = []
    for r in rows:
        if isinstance(r, dict):
            t, o, h, l, c, v = (r.get(k) for k in ("timestamp", "open", "high", "low", "close", "volume"))
        else:
            t, o, h, l, c = r[:5]
            v = r[5] if len(r) > 5 else None
        if isinstance(t, str):
            dt = datetime.fromisoformat(t)
            dt = dt.replace(tzinfo=IST) if dt.tzinfo is None else dt
            t = dt.timestamp()
        t = int(t / 1000) if t > 1e12 else int(t)
        hm = datetime.fromtimestamp(t, IST)
        if (hm.hour, hm.minute) >= _close() or None in (o, h, l, c):
            continue
        out.append({"t": t, "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": v})
    return sorted(out, key=lambda b: b["t"])


def parse_oi(raw) -> dict:
    r = _unwrap(raw)
    if isinstance(r, dict) and r.get("error") and "charts" not in r:  # e.g. before 9:15: "data isn't available yet"
        raise ValueError(f"Groww: {r['error']}")
    chart = r["charts"][0]["chart"]
    strikes = [int(float(k)) for k in chart["xAxis"]["categories"]]
    series = {s["name"]: [p["y"] if isinstance(p, dict) else p for p in s["data"]] for s in chart["series"]}
    m = re.search(r"Expiry:\s*(\d{4}-\d{2}-\d{2})", r.get("note", ""))
    return {"spot": r["meta"]["spot_price"], "pcr": r["metrics"]["pcr"], "atm": int(r["metrics"]["atm_strike"]),
            "lot_size": r["metrics"].get("lot_size"), "total_call_oi": r["metrics"]["total_call_oi"],
            "total_put_oi": r["metrics"]["total_put_oi"], "expiry": m.group(1) if m else None,
            "strikes": strikes, "ce_oi": series.get("Call OI", []), "pe_oi": series.get("Put OI", [])}


def greeks_query(expiry: date, strike: int, side: str) -> str:
    # Exact contract ids match reliably; Groww's fuzzy text search can return the CE for a "… pe" query.
    return trading_symbol(expiry, strike, side)


# ── clocks ──────────────────────────────────────────────────────────────────
class RealClock:
    frozen = None
    speed = 1.0

    def now(self) -> float:
        return time.time()


class SimClock:
    """Sim time starts at `start` and runs `speed`× faster than real time; can pause."""

    def __init__(self, start: float, speed: float):
        self.start, self.speed, self.real0 = start, speed, time.time()
        self.frozen: float | None = None

    def now(self) -> float:
        if self.frozen is not None:
            return self.frozen
        return self.start + (time.time() - self.real0) * self.speed

    def pause(self) -> None:
        if self.frozen is None:
            self.frozen = self.now()

    def resume(self) -> None:
        if self.frozen is not None:
            self.start, self.real0, self.frozen = self.frozen, time.time(), None

    def jump(self, ts: float) -> None:
        self.start, self.real0 = ts, time.time()
        if self.frozen is not None:
            self.frozen = ts


# ── the feed (same code for live and dry run) ───────────────────────────────
class GrowwFeed:
    def __init__(self, name: str, call_tool, clock, tools_cfg, ready=None):
        self.name, self.call_tool, self.clock, self.tools_cfg = name, call_tool, clock, tools_cfg
        self._ready = ready or (lambda: (True, ""))

    def ready(self) -> tuple[bool, str]:
        return self._ready()

    def _tool(self, key: str) -> tuple[str, dict]:
        spec = self.tools_cfg().get(key) or {}
        return spec.get("tool"), dict(spec.get("args") or {})

    async def candles(self, tf: str) -> list[dict]:
        tool, args = self._tool("candles")
        args.update(interval_in_minutes=TF_SECONDS[tf] // 60)
        return parse_candles(await self.call_tool(tool, args))

    async def candles_1m(self) -> list[dict]:
        """Today's 1-minute NIFTY candles (price action check on the entry candle)."""
        tool, args = self._tool("candles")
        args.update(interval_in_minutes=1, last_n_days=1)
        return parse_candles(await self.call_tool(tool, args))

    async def futures_candles(self) -> list[dict]:
        tool, args = self._tool("futures_candles")
        if not tool:
            return []
        return parse_candles(await self.call_tool(tool, args))

    async def option_chain(self) -> dict:
        """Assemble a full chain: OI walls/PCR (OI analysis) + greeks and LTP for ATM ±N strikes."""
        from . import instrument as inst
        if self.name != "dryrun":
            await inst.ensure_csv()
        n = int((self.tools_cfg().get("greeks") or {}).get("strikes_each_side", 4))
        if self.name != "dryrun":
            n = max(n, int(inst.I.get("strikes_each_side") or 0))  # reach max_itm_points deep (≤ 200 NIFTY-equivalent)
        if self.name != "dryrun" and not inst.I.get("oi_symbol"):
            return await self._chain_no_oi(n)
        tool, args = self._tool("oi_analysis")
        oi = parse_oi(await self.call_tool(tool, args))
        expiry = date.fromisoformat(oi["expiry"])
        step = inst.I["strike_step"] if self.name != "dryrun" else 50
        near = [oi["atm"] + i * step for i in range(-n, n + 1)]
        rows = {k: {"strike": k, "CE": {"oi": c}, "PE": {"oi": p}} for k, c, p in zip(oi["strikes"], oi["ce_oi"], oi["pe_oi"])}
        for k in near:
            rows.setdefault(k, {"strike": k, "CE": {"oi": 0}, "PE": {"oi": 0}})
        # greeks (≤20 contracts per call)
        gtool, gargs = self._tool("greeks")
        queries = [greeks_query(expiry, k, sd) for k in near for sd in ("CE", "PE")]
        greeks = []
        for i in range(0, len(queries), 20):  # ≤ 20 contracts per call
            g = _unwrap(await self.call_tool(gtool, {**gargs, "search_queries": [inst.query_id(q) for q in queries[i:i + 20]],
                                                      "expiry": expiry.isoformat()}))
            greeks += (g or {}).get("fno_contract_greeks", [])
        for x in greeks:
            k, sd = int(x["strikePrice"]), x["optionType"]
            if k in rows:
                rows[k][sd].update(delta=x.get("delta"), theta=x.get("theta"), gamma=x.get("gamma"),
                                   vega=x.get("vega"), iv=x.get("iv"), symbol=x.get("growwContractId"))
        # LTP + volume
        ltool, largs = self._tool("ltp")
        syms = [trading_symbol(expiry, k, sd) for k in near for sd in ("CE", "PE")]
        lp = _unwrap(await self.call_tool(ltool, {**largs, "search_queries": [inst.query_id(x) for x in syms]}))
        by_sym = {inst.symbol_of(v): v for v in ((lp or {}).get("ltp_results") or {}).values()}
        for k in near:
            for sd in ("CE", "PE"):
                q = by_sym.get(trading_symbol(expiry, k, sd))
                leg = rows[k][sd]
                leg.setdefault("symbol", trading_symbol(expiry, k, sd))
                if q:
                    leg.update(ltp=q.get("ltp"), volume=q.get("volume"), contract_oi=q.get("open_interest"))
        out = []
        for k in sorted(rows):
            r = rows[k]
            for sd in ("CE", "PE"):
                for f in ("ltp", "volume", "symbol", "delta", "theta", "gamma", "vega", "iv"):
                    r[sd].setdefault(f, None)
            out.append(r)
        return {"spot": oi["spot"], "pcr": oi["pcr"], "atm": oi["atm"], "expiry": oi["expiry"],
                "lot_size": oi["lot_size"], "total_call_oi": oi["total_call_oi"], "total_put_oi": oi["total_put_oi"],
                "rows": out}

    async def _chain_no_oi(self, n: int) -> dict:
        """MCX (Natural Gas): Groww has no OI analysis and no greeks there. Chain = ATM ±n strikes of the nearest
        expiry from Groww's instrument list, premiums from get_ltp, IV/delta/theta from the premium (Black-Scholes)
        on the near-month future. No OI → PCR and OI walls are None (R4–R6 are skipped for this instrument)."""
        from . import instrument as inst
        expiry = inst.expiry()
        if not expiry:
            raise ValueError(f"Groww's instrument list has no {inst.NAME} options")
        args, pick = inst.spot_call()
        ltool, largs = self._tool("ltp")
        res = (_unwrap(await self.call_tool(ltool, {**largs, **args})) or {}).get("ltp_results") or {}
        q = pick(res)
        if not q or not q.get("ltp"):
            raise ValueError(f"Groww: no live price for {inst.NAME}")
        spot = float(q["ltp"])
        step = inst.I["strike_step"]
        atm = int(round(spot / step) * step)
        near = [atm + i * step for i in range(-n, n + 1)]
        syms = {(k, sd): trading_symbol(expiry, k, sd) for k in near for sd in ("CE", "PE")}
        lp = _unwrap(await self.call_tool(ltool, {**largs, "search_queries": [inst.query_id(x) for x in syms.values()]}))
        by_sym = {inst.symbol_of(v): v for v in ((lp or {}).get("ltp_results") or {}).values()}
        yrs = inst.years_to(expiry, self.clock.now())
        out = []
        for k in near:
            r = {"strike": k}
            for sd in ("CE", "PE"):
                v = by_sym.get(syms[(k, sd)]) or {}
                leg = {"oi": 0, "symbol": syms[(k, sd)], "ltp": v.get("ltp"), "volume": v.get("volume"), "contract_oi": None,
                       "delta": None, "theta": None, "gamma": None, "vega": None, "iv": None}
                if v.get("ltp"):
                    leg.update(inst.implied(float(v["ltp"]), spot, k, yrs, sd) or {})
                r[sd] = leg
            out.append(r)
        return {"spot": spot, "pcr": None, "atm": atm, "expiry": expiry.isoformat(), "lot_size": inst.lot_size(),
                "total_call_oi": None, "total_put_oi": None, "no_oi": True, "rows": out}


# ── dry-run backend: answers Groww's tools with Groww's payload shapes ─────────
def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _bs(spot: float, k: float, t_years: float, iv: float, side: str) -> dict:
    t = max(t_years, 1 / (365 * 24 * 12))
    s = iv * math.sqrt(t)
    d1 = (math.log(spot / k) + 0.5 * iv * iv * t) / s
    d2 = d1 - s
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    if side == "CE":
        price, delta = spot * _ncdf(d1) - k * _ncdf(d2), _ncdf(d1)
    else:
        price, delta = k * _ncdf(-d2) - spot * _ncdf(-d1), _ncdf(d1) - 1
    theta = -(spot * pdf * iv) / (2 * math.sqrt(t)) / 365
    return {"price": max(price, 0.05), "delta": delta, "theta": theta, "gamma": pdf / (spot * s),
            "vega": spot * pdf * math.sqrt(t) / 100}


def _wrap(result, at: float) -> dict:
    return {"result": result, "result_timestamp": datetime.fromtimestamp(at, IST).strftime("%Y-%m-%d %A %I:%M:%S %p IST")}


class GrowwMock:
    """Scripted session. scenario: 'bull' (CALL setup) or 'bear' (PUT setup)."""

    def __init__(self, scenario: str = "bull", speed: float = 120.0, base: float = 25900.0, day: date | None = None):
        self.scenario, self.base = scenario, base
        d = day or datetime.now(IST).date()
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        self.day = d
        self.clock = SimClock(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp(), speed)
        self.clock.start_day = self.clock.start
        self.minutes: list[tuple[int, float]] = []
        self.seed = None
        self.support = self.resistance = None
        exp = d
        while exp.weekday() != 1:  # NIFTY weekly expiry Tuesday
            exp += timedelta(days=1)
        self.expiry = exp

    # scripted path ----------------------------------------------------------
    def build(self, accept) -> None:
        for seed in range(1, 400):
            self._gen(seed)
            if accept(self):
                self.seed = seed
                return
        self._gen(1)

    def _gen(self, seed: int) -> None:
        rnd = random.Random(seed)
        sign = 1 if self.scenario == "bull" else -1
        mins: list[tuple[int, float]] = []
        price = self.base - sign * 120
        days, d = [], self.day - timedelta(days=1)
        while len(days) < 11:  # ≥ 10 sessions so the 10-day average range (move room rule) works
            if d.weekday() < 5:
                days.append(d)
            d -= timedelta(days=1)
        for d in reversed(days):
            t0 = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp()
            for m in range(375):
                price += rnd.gauss(sign * 0.08, 7.0)  # ≈ 200–250 pt daily range, so a trend day has room
                mins.append((int(t0 + m * 60), price))
        t0 = datetime(self.day.year, self.day.month, self.day.day, 9, 15, tzinfo=IST).timestamp()
        legs = [(25, +45), (rnd.randint(20, 35), -rnd.randint(25, 40)), (20, +rnd.randint(45, 65)),
                (90, +rnd.randint(40, 90)), (215, rnd.randint(-40, 40))]
        price += sign * 5
        m = 0
        for n, move in legs:
            for _ in range(n):
                price += sign * move / n + rnd.gauss(0, 1.6)
                mins.append((int(t0 + m * 60), price))
                m += 1
        self.minutes = mins

    def set_levels(self, signal_spot: float) -> None:
        if self.scenario == "bull":
            self.support = int(math.floor((signal_spot - 20) / 50) * 50)
            self.resistance = self.support + 250
        else:
            self.resistance = int(math.ceil((signal_spot + 20) / 50) * 50)
            self.support = self.resistance - 250

    def _price_at(self, ts: float) -> float:
        last = self.minutes[0][1]
        for t, p in self.minutes:
            if t + 60 > ts:
                break
            last = p
        return last

    # Groww tool responses -------------------------------------------------------
    async def call_tool(self, name: str, args: dict):
        at = self.clock.now()
        return getattr(self, "_t_" + name)(args, at)

    def _t_fetch_historical_candle_data(self, args: dict, at: float) -> dict:
        step = int(args.get("interval_in_minutes", 5)) * 60
        fut = args.get("segment") == "FNO" and "fut" in str(args.get("company_name", "")).lower()
        bars: dict[int, dict] = {}
        prev = None
        for t, p in self.minutes:
            if t + 60 > at:
                break
            day0 = datetime.fromtimestamp(t, IST).replace(hour=9, minute=15, second=0).timestamp()
            b = int(day0 + ((t - day0) // step) * step)
            if b not in bars:
                o = prev if prev is not None else p
                bars[b] = {"timestamp": datetime.fromtimestamp(b, IST).strftime("%Y-%m-%dT%H:%M:%S"),
                           "open": round(o, 2), "high": round(max(o, p), 2), "low": round(min(o, p), 2),
                           "close": round(p, 2), "volume": None}  # index candles carry no volume on Groww
                if fut:
                    bars[b]["volume"] = 0.0
            else:
                r = bars[b]
                r["high"], r["low"], r["close"] = round(max(r["high"], p), 2), round(min(r["low"], p), 2), round(p, 2)
            if fut:  # mimic futures volume: more on big moves
                bars[b]["volume"] += 2000 + 600 * abs(p - (prev if prev is not None else p))
            prev = p
        c = list(bars.values())
        return _wrap({"coverage": {"requested": "dry run", "covered": "dry run", "complete": True},
                      "summary": {"candle_count": len(c)}, "candles": c}, at)

    def _chain_point(self, k: int, side: str, at: float) -> dict:
        spot = self._price_at(at)
        exp_t = datetime(self.expiry.year, self.expiry.month, self.expiry.day, 15, 30, tzinfo=IST).timestamp()
        iv = 0.165 + 0.00012 * abs(k - spot) / 10
        g = _bs(spot, k, max(exp_t - at, 300) / (365 * 86400), iv, side)
        return {**g, "iv": iv * 100}

    def _oi(self, k: int, side: str, spot: float) -> float:
        bull = self.scenario == "bull"
        oi = 6.0e6 * math.exp(-abs(k - spot) / 400) + 1.5e6
        if side == "PE" and k == self.support:
            oi += 2.6e7
        if side == "CE" and k == self.resistance:
            oi += 2.3e7
        if side == "PE" and k < spot:
            oi *= 1.6 if bull else 0.7
        if side == "CE" and k > spot:
            oi *= 0.7 if bull else 1.6
        return round(oi * random.Random(hash((k, side))).uniform(0.95, 1.05))

    def _t_get_open_interest_analysis(self, args: dict, at: float) -> dict:
        spot = self._price_at(at)
        atm = int(round(spot / 50) * 50)
        strikes = list(range(atm - 500, atm + 550, 50))
        ce = [self._oi(k, "CE", spot) for k in strikes]
        pe = [self._oi(k, "PE", spot) for k in strikes]
        tc, tp = sum(ce) * 1.8, sum(pe) * 1.8  # totals include far strikes, like Groww's
        return _wrap({"symbol": "NIFTY",
                      "meta": {"symbol": "NIFTY", "spot_price": round(spot, 2), "api_pcr": tp / tc, "lot_size": 65, "asset_type": "INDICES"},
                      "metrics": {"pcr": tp / tc, "atm_strike": float(atm), "lot_size": 65, "total_call_oi": tc, "total_put_oi": tp},
                      "charts": [{"chart": {"title": {"text": "NIFTY OI Structure"}, "xAxis": {"categories": [str(k) for k in strikes]},
                                            "series": [{"name": "Call OI", "type": "column", "data": [{"y": v} for v in ce]},
                                                       {"name": "Put OI", "type": "column", "data": [{"y": v} for v in pe]}]}}],
                      "note": f"Expiry: {self.expiry.isoformat()} (NSE) | Time: 09:15 - 15:40"}, at)

    def _t_get_greeks_for_fno_contract(self, args: dict, at: float) -> dict:
        out = []
        for q in args.get("search_queries", []):
            m = re.match(r"NIFTY\d{2}\w\d{2}(\d+)(CE|PE)", q)
            if not m:
                continue
            k, sd = int(m.group(1)), m.group(2)
            g = self._chain_point(k, sd, at)
            out.append({"symbol": "NIFTY", "growwContractId": trading_symbol(self.expiry, k, sd), "stockSegment": "FNO",
                        "stockExchange": "NSE", "expiryDate": self.expiry.isoformat(), "optionType": sd,
                        "strikePrice": float(k), "rho": 0.0, "delta": round(g["delta"], 4), "gamma": round(g["gamma"], 4),
                        "iv": round(g["iv"], 4), "theta": round(g["theta"], 2), "vega": round(g["vega"], 4)})
        return _wrap({"fno_contract_greeks": out}, at)

    def _t_get_ltp(self, args: dict, at: float) -> dict:
        res = {}
        spot = self._price_at(at)
        for q in args.get("search_queries", []):
            m = re.match(r"NIFTY\d{2}\w\d{2}(\d+)(CE|PE)", q)
            if not m:
                continue
            k, sd = int(m.group(1)), m.group(2)
            g = self._chain_point(k, sd, at)
            oi = self._oi(k, sd, spot)
            key = f"NSE-NIFTY {self.expiry:%d %b} {k} {'Call' if sd == 'CE' else 'Put'}"
            res[key] = {"symbol": q, "ltp": round(g["price"], 2), "volume": int(oi / 65 * random.Random(hash((k, sd, int(at // 60)))).uniform(0.5, 2)),
                        "open_interest": round(oi / 65), "prev_open_interest": round(oi / 70)}
        return _wrap({"ltp_results": res}, at)
