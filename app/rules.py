"""Rule engine: evaluates config/rules.yaml on closed candles and produces trade setups.

Also has a simple backtester that replays the rules over loaded candles, using
index-point SL/target, so you can see how a rule set would have fired.
"""
from __future__ import annotations

import re
from datetime import datetime

from .indicators import (IST, adx, atr, body_engulfs, cpr, day_levels, ema, ext_atr, ist_date, macd_hist, opening_signal,
                         pullback, rsi, supertrend_dir, vol_ratio, vwap, day_room)
from . import strength
from .groww_data import TF_SECONDS

OPS = {
    "gt": lambda a, b, pa, pb: a > b,
    "lt": lambda a, b, pa, pb: a < b,
    "gte": lambda a, b, pa, pb: a >= b,
    "lte": lambda a, b, pa, pb: a <= b,
    "cross_above": lambda a, b, pa, pb: pa is not None and pb is not None and pa <= pb and a > b,
    "cross_below": lambda a, b, pa, pb: pa is not None and pb is not None and pa >= pb and a < b,
    "rising": lambda a, b, pa, pb: pa is not None and a > pa,     # b ignored
    "falling": lambda a, b, pa, pb: pa is not None and a < pa,    # b ignored
}
UNARY = {"rising", "falling"}
OPERAND = re.compile(r"^(close|open|high|low|supertrend_dir|prev_day_high|prev_day_low|orb_high|orb_low|opening_signal"
                     r"|macd_hist|adx|pdi|mdi|cpr_tc|cpr_bc|pivot|vwap|vol_ratio|pullback|ext_atr|adr|room_up|room_down|rsi_chg|macd_atr|range_atr|body|sup_dist|res_dist|close_pos|first_body|prev_high|prev_low|prev2_high|prev2_low|run_up|run_down|day_eff"
                     r"|(ema|rsi|atr)_(\d+))$")
TFS = {**TF_SECONDS, "fut5m": 300}  # fut5m = NIFTY futures 5m candles (have volume → VWAP)


class Series:
    """Lazily computed indicator series for one timeframe."""

    def __init__(self, candles: list[dict], cfg: dict):
        self.c = candles
        self.cfg = cfg
        self._cache: dict[str, list] = {}

    def get(self, name: str) -> list:
        if name in self._cache:
            return self._cache[name]
        c = self.c
        closes = [b["c"] for b in c]
        if name in ("close", "open", "high", "low"):
            s = [b[name[0]] for b in c]
        elif name == "supertrend_dir":
            st = self.cfg.get("supertrend", {})
            s = supertrend_dir(c, st.get("period", 10), st.get("multiplier", 3))
        elif name == "opening_signal":
            o = self.cfg.get("opening", {})
            s = opening_signal(c, o.get("first_candle_minutes", 15), o.get("second_candle_minutes", 10),
                               o.get("min_body_points", 10))
        elif name == "pullback":
            s = pullback(c, self.get("ema_9"))
        elif name == "ext_atr":
            s = ext_atr(c, self.get("ema_20"), self.get("atr_14"))
        elif name == "macd_hist":
            s = macd_hist(closes)
        elif name in ("adx", "pdi", "mdi"):
            self._cache.update(adx(c, self.cfg.get("strength", {}).get("adx_period", 14)))
            return self._cache[name]
        elif name in ("adr", "room_up", "room_down"):
            mr = self.cfg.get("move_room", {})
            self._cache.update(day_room(c, mr.get("adr_days", 10), mr.get("min_days", 5)))
            return self._cache[name]
        elif name in ("cpr_tc", "cpr_bc", "pivot"):
            self._cache.update(cpr(c))
            return self._cache[name]
        elif name == "rsi_chg":  # RSI 14 change over the last 2 candles (research 2026-12-09: "RSI strong but cooling")
            r = self.get("rsi_14")
            s = [r[i] - r[i - 2] if i >= 2 and r[i] is not None and r[i - 2] is not None else None for i in range(len(r))]
        elif name == "macd_atr":  # MACD histogram in ATRs (comparable across volatile and quiet days)
            s = [m / a if m is not None and a else None for m, a in zip(self.get("macd_hist"), self.get("atr_14"))]
        elif name == "body":  # candle body in NIFTY points: close − open (+ green, − red)
            s = [b["c"] - b["o"] for b in c]
        elif name == "first_body":  # user, 2026-12-15: body of TODAY's first candle (9:15): + green, − red
            s, day, fb = [], None, None
            for b in c:
                d = ist_date(b["t"])
                if d != day:
                    day, fb = d, b["c"] - b["o"]
                s.append(fb)
        elif name in ("prev_high", "prev_low"):  # the previous candle's high / low (breaking it = momentum)
            k = name[5]
            s = [None] + [b[k] for b in c[:-1]]
        elif name == "day_eff":  # user, 2026-12-15 ("sentiment from the morning"): (close − 9:15 open) / day range so far,
            # signed: +0.35 = NIFTY kept 35% of today's range going UP, −0.35 = down
            s, day, o, hi, lo = [], None, None, None, None
            for b in c:
                d = ist_date(b["t"])
                if d != day:
                    day, o, hi, lo = d, b["o"], b["h"], b["l"]
                hi, lo = max(hi, b["h"]), min(lo, b["l"])
                s.append((b["c"] - o) / (hi - lo) if hi > lo else 0.0)
        elif name in ("run_up", "run_down"):  # user, 2026-12-15: 1 = the move is continuous: the previous candle broke
            # its own previous high (up) / low (down) with no lower low / higher high; on the 9:20 candle the previous one
            # is the day's first candle, which counts as the start of the run (its colour is checked by first_body)
            s = [None, None]
            for i in range(2, len(c)):
                p, pp = c[i - 1], c[i - 2]
                if ist_date(pp["t"]) != ist_date(p["t"]):
                    s.append(1)
                elif name == "run_up":
                    s.append(1 if p["h"] > pp["h"] and p["l"] >= pp["l"] else 0)
                else:
                    s.append(1 if p["l"] < pp["l"] and p["h"] <= pp["h"] else 0)
            s = s[:len(c)]
        elif name in ("prev2_high", "prev2_low"):  # two candles back (prev_low < prev2_low = the move was already going)
            k = name[6]
            s = [None, None] + [b[k] for b in c[:-2]]
        elif name == "range_atr":  # this candle's high − low in ATRs (small = calm candle)
            s = [(b["h"] - b["l"]) / a if a else None for b, a in zip(c, self.get("atr_14"))]
        elif name in ("sup_dist", "res_dist"):  # user, 2026-12-11: how close this candle came to the 9:15–9:35 low / high
            lo, hi = self.get("orb_low"), self.get("orb_high")
            s = [(b["l"] - l if l is not None else None) if name == "sup_dist" else (h - b["h"] if h is not None else None)
                 for b, l, h in zip(c, lo, hi)]
        elif name == "close_pos":  # where the candle closed in its range: 1 = at the high (strong green), 0 = at the low
            s = [(b["c"] - b["l"]) / (b["h"] - b["l"]) if b["h"] > b["l"] else 0.5 for b in c]
        elif name == "vwap":
            s = vwap(c)
        elif name == "vol_ratio":
            s = vol_ratio(c, self.cfg.get("strength", {}).get("volume_lookback", 20))
        elif name in ("prev_day_high", "prev_day_low", "orb_high", "orb_low"):
            lv = day_levels(c, self.cfg.get("orb_minutes", 15))
            self._cache.update(lv)
            return lv[name]
        else:
            kind, n = name.rsplit("_", 1)
            n = int(n)
            s = {"ema": lambda: ema(closes, n), "rsi": lambda: rsi(closes, n), "atr": lambda: atr(c, n)}[kind]()
        self._cache[name] = s
        return s


def validate(cfg: dict) -> list[str]:
    errs = []
    if cfg.get("entry_timeframe") not in TF_SECONDS:
        errs.append(f"entry_timeframe must be one of {list(TF_SECONDS)}")
    for s in cfg.get("setups", []):
        if s.get("side") not in ("CE", "PE"):
            errs.append(f"{s.get('id')}: side must be CE or PE")
        for cond in s.get("all", []):
            if cond.get("tf") not in TFS:
                errs.append(f"{s.get('id')}: bad tf {cond.get('tf')}")
            if cond.get("op") not in OPS:
                errs.append(f"{s.get('id')}: bad op {cond.get('op')}")
            if cond.get("tf") != "5m" and "opening_signal" in (cond.get("a"), cond.get("b")):
                errs.append(f"{s.get('id')}: opening_signal is only defined on 5m")
            for k in ("a", "b"):
                if k == "b" and cond.get("op") in UNARY:
                    continue
                v = cond.get(k)
                if not isinstance(v, (int, float)) and not OPERAND.match(str(v)):
                    errs.append(f"{s.get('id')}: unknown operand {v}")
    if not cfg.get("setups"):
        errs.append("no setups defined")
    ex = cfg.get("exits") or {}
    sl, tg = ex.get("sl"), ex.get("target")
    if sl is not None and (not isinstance(sl, dict) or sl.get("unit") not in ("pct", "points")
                           or not isinstance(sl.get("value"), (int, float)) or sl["value"] <= 0):
        errs.append("exits.sl must be {unit: pct|points, value: > 0}")
    if tg is not None:
        if not isinstance(tg, dict) or tg.get("unit") not in ("pct", "points"):
            errs.append("exits.target.unit must be pct or points")
        else:
            for k in ("normal", "trend_min", "trend_max", "trend_no_level"):
                if k in tg and (not isinstance(tg[k], (int, float)) or tg[k] <= 0):
                    errs.append(f"exits.target.{k} must be a number > 0")
            if tg.get("trend", "chart") != "chart" and not isinstance(tg.get("trend"), (int, float)):
                errs.append("exits.target.trend must be chart or a number")
    tr = ex.get("trailing")
    if tr is not None:
        if not isinstance(tr, dict) or not isinstance(tr.get("enabled", False), bool):
            errs.append("exits.trailing.enabled must be true or false")
        else:
            for k in ("points", "start", "distance", "step", "tight"):
                if k in tr and (not isinstance(tr[k], (int, float)) or isinstance(tr[k], bool) or tr[k] <= 0):
                    errs.append(f"exits.trailing.{k} must be a number of option points > 0")
    sz = cfg.get("sizing") or {}
    if sz.get("mode", "fixed") not in ("fixed", "capital"):
        errs.append("sizing.mode must be fixed or capital")
    if sz.get("mode", "fixed") == "fixed" and not (isinstance(sz.get("lots", 1), int) and sz.get("lots", 1) >= 1):
        errs.append("sizing.lots must be a whole number ≥ 1")
    return errs


def _hhmm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg

    def _index_at(self, candles: list[dict], tf: str, t_end: int) -> int | None:
        """Last candle of `tf` that has CLOSED by time t_end."""
        step = TFS[tf]
        idx = None
        for i in range(len(candles) - 1, -1, -1):
            if candles[i]["t"] + step <= t_end:
                idx = i
                break
        return idx

    def day_bias(self, series: dict[str, Series], entry_idx: int) -> dict | None:
        """The day's side, decided once at `day_bias.at` (default 09:30) from the 10 core strength indicators.
        Indicators use all candles since 9:15 (and earlier days); only the decision waits for 9:30."""
        db = self.cfg.get("day_bias", {})
        if not db.get("enabled", True) or "15m" not in series:
            return None
        etf = self.cfg["entry_timeframe"]
        c = series[etf].c
        day = ist_date(c[entry_idx]["t"])
        h, m = _hhmm(db.get("at", "09:30"))
        k = None
        for j in range(entry_idx, -1, -1):
            if ist_date(c[j]["t"]) != day:
                break
            ct = datetime.fromtimestamp(c[j]["t"] + TF_SECONDS[etf], IST)
            if (ct.hour, ct.minute) == (h, m):
                k = j
                break
        if k is None:
            return None
        cache = self.__dict__.setdefault("_bias", {})
        key = (day, c[k]["t"])
        if key not in cache:
            sc = strength.score(series, k, self.cfg)
            ce, pe, need, gap = sc["core_CE"], sc["core_PE"], db.get("min_votes", 7), db.get("min_gap", 4)
            side = "CE" if ce >= need and ce - pe >= gap else "PE" if pe >= need and pe - ce >= gap else None
            cache[key] = {"side": side, "ce": ce, "pe": pe, "total": sc["core_total"], "at": f"{h}:{m:02d}"}
        return cache[key]

    def choppy(self, series: dict[str, Series], entry_idx: int) -> dict | None:
        """User's experience (2026-12-09), tested on 60 days: judge the first hour 9:15–10:30. If NIFTY's net move
        (9:15 open → 10:30 close) is under `min_efficiency` of that hour's high–low range, the day is CHOPPY: no new
        trades after 10:30. (P1|P3 69% → 77%, losses 19 → 9; same result for any threshold 0.30–0.50.)"""
        cc = self.cfg.get("choppy_day", {})
        if not cc.get("enabled"):
            return None
        etf = self.cfg["entry_timeframe"]
        c = series[etf].c
        day = ist_date(c[entry_idx]["t"])
        first = []
        for j in range(entry_idx, -1, -1):
            if ist_date(c[j]["t"]) != day:
                break
            first.append(j)
        first = sorted(first)[: int(cc.get("candles", 15))]
        if len(first) < int(cc.get("candles", 15)) or first[-1] > entry_idx:
            return None
        bars = [c[j] for j in first]
        net = bars[-1]["c"] - bars[0]["o"]
        rng = max(b["h"] for b in bars) - min(b["l"] for b in bars)
        eff = abs(net) / rng if rng else 0.0
        return {"choppy": eff < float(cc.get("min_efficiency", 0.35)), "efficiency": round(eff, 2), "net": round(net, 1),
                "range": round(rng, 1), "at": cc.get("at", "10:30")}

    def evaluate_at(self, series: dict[str, Series], entry_idx: int, observe: bool = False) -> list[dict]:
        """observe=True (live desk + replay): also evaluate after no_entry_after until session.observe_until; those hits
        carry late=True and are only paper-tracked, never counted (user, 2026-12-08: keep watching to 15:20).
        The backtest leaves observe off, so its numbers are the 9:35–12:15 rules only."""
        cfg = self.cfg
        etf = cfg["entry_timeframe"]
        bar = series[etf].c[entry_idx]
        t_end = bar["t"] + TF_SECONDS[etf]
        close_time = datetime.fromtimestamp(t_end, IST)
        sess = cfg.get("session", {})
        hm = (close_time.hour, close_time.minute)
        if hm < _hhmm(sess.get("no_entry_before", "09:15")):
            return []
        default_end = sess.get("no_entry_after", "15:00")
        # a setup may count until its own `until` (e.g. "14:00"); after that it is only watched (observe=True)
        last_end = max([_hhmm(default_end)] + [_hhmm(s["until"]) for s in cfg.get("setups", [])
                                               if s.get("until") and s.get("enabled", True) is not False])
        late = hm > last_end
        if late and not (observe and hm <= _hhmm(sess.get("observe_until", "15:00"))):
            return []
        wd = close_time.strftime("%a")  # Mon, Tue …
        hits = []
        sc_cache = None
        bias = self.day_bias(series, entry_idx)
        only = bias["side"] if bias and cfg.get("day_bias", {}).get("filter") else None
        for setup in cfg.get("setups", []):
            if setup.get("enabled", True) is False:
                continue
            if only and setup["side"] != only:
                continue  # trade only with the 9:30 day bias
            nb = setup.get("not_before")  # per-setup earliest candle close, e.g. "09:40"
            if nb and (close_time.hour, close_time.minute) < _hhmm(nb):
                continue
            details, ok = [], True
            vt = setup.get("votes")  # user, 2026-12-15: indicator setup: ≥ need of the core strength indicators agree
            if vt:
                if "15m" not in series:
                    continue
                if sc_cache is None:
                    sc_cache = strength.score(series, entry_idx, cfg)
                me, other = (sc_cache["core_CE"], sc_cache["core_PE"]) if setup["side"] == "CE" else (sc_cache["core_PE"], sc_cache["core_CE"])
                v_ok = me >= vt.get("need", 9) and other <= vt.get("max_opposite", 1)
                details.append({"tf": "5m", "a": f"indicators for {setup['side']}", "op": "gte", "b": vt.get("need", 9),
                                "a_val": me, "b_val": vt.get("need", 9), "pass": v_ok,
                                "note": f"{me}/{sc_cache['core_total']} agree, {other} against (max {vt.get('max_opposite', 1)})"})
                ok = ok and v_ok
            for cond in setup.get("all", []):
                tf = cond["tf"]
                opt = bool(cond.get("optional"))  # optional: shown, never blocks (user, 2026-12-08: MACD, volume)
                if tf not in series:
                    if opt:
                        continue
                    ok = False
                    break
                i = entry_idx if tf == etf else self._index_at(series[tf].c, tf, t_end)
                if i is None or i < 1:
                    if opt:
                        continue
                    ok = False
                    break
                if ist_date(series[tf].c[i]["t"]) != ist_date(bar["t"]) and tf != etf:
                    pass  # higher-TF bar from earlier in the day/previous day is fine
                a, pa = self._val(series[tf], cond["a"], i)
                b, pb = self._val(series[tf], cond.get("b"), i)
                passed = a is not None and b is not None and OPS[cond["op"]](a, b, pa, pb)
                details.append({**cond, "a_val": _r(a), "b_val": _r(b), "pass": bool(passed)})
                if not passed and not opt:
                    ok = False
            if ok:
                # counted only on the setup's `days` and up to its `until`; otherwise WATCH ONLY (paper-tracked, not counted)
                s_late = hm > _hhmm(setup.get("until", default_end))
                s_off_day = bool(setup.get("days")) and wd not in setup["days"]
                watch_only = bool(setup.get("watch_only"))  # user, 2026-12-15: shown + paper-tracked, never counted
                if (s_late or s_off_day or watch_only) and not observe:
                    continue
                if (watch_only or setup.get("scalp")) and s_late:
                    continue  # watch-only / scalp setups stop at their own `until` (no all-day watching)
                if (s_late or late) and not (hm <= _hhmm(sess.get("observe_until", "15:00"))):
                    continue
                sl, tgt = levels(series[etf].c, entry_idx, setup["side"], cfg.get("exits", {}))
                h = {"setup": setup["id"], "side": setup["side"], "bar_time": bar["t"],
                     "close_time": t_end, "spot": bar["c"], "index_sl": sl, "index_target": tgt,
                     "conditions": details}
                for k in ("exits", "chain", "max_per_day"):  # per-setup overrides (opening scalp: ATM, SL15/T25, 1 a day)
                    if setup.get(k) is not None:
                        h["setup_" + k] = setup[k]
                if setup.get("scalp"):
                    h["scalp"] = True
                if watch_only:
                    h.update(late=True, watch_only=True,
                             watch_why=f"WATCH ONLY: {setup.get('label') or setup['id']} is under test, not counted")
                elif s_off_day:
                    h.update(late=True, watch_why=f"outside the entry window ({wd}: this setup counts only on "
                                                  f"{'/'.join(setup['days'])}, watch only)")
                elif s_late:
                    h.update(late=True, watch_why=f"after the {setup.get('until', default_end)} entry window")
                hits.append(h)
        ch_ = self.choppy(series, entry_idx) if hits else None
        if ch_ and ch_["choppy"] and hm > _hhmm(ch_["at"]):
            if not observe:
                hits = []
            for h in hits:  # watch only: paper-tracked, not counted
                h.update(late=True, watch_why=(f"CHOPPY DAY: NIFTY moved {ch_['net']:+.0f} of a {ch_['range']:.0f}-pt range 9:15–"
                                               f"{ch_['at']} ({ch_['efficiency']:.0%}, entry window closed)"))
        pa = cfg.get("price_action", {})
        if hits and pa.get("enabled"):
            keep = []
            for h in hits:
                chk = self.price_action(series, entry_idx, h["side"])
                h["price_action"] = chk
                if chk["ok"] or not pa.get("filter", True):  # filter: false = shown, never watch-only (user, 2026-12-10)
                    keep.append(h)
                elif observe:  # watch only: paper-tracked, not counted
                    h.update(late=True, watch_why=f"WEAK PRICE ACTION: {chk['why']}")
                    keep.append(h)
            hits = keep
        if cfg.get("strength", {}).get("enabled", True) and "15m" in series:
            sc = strength.score(series, entry_idx, cfg)
            for h in hits:
                h["strength"] = sc
            side = strength.entry_side(sc, cfg)
            if side and not any(h["side"] == side for h in hits):
                sl, tgt = levels(series[etf].c, entry_idx, side, cfg.get("exits", {}))
                hits.append({"setup": f"strength_{side.lower()}", "side": side, "bar_time": bar["t"],
                             "close_time": t_end, "spot": bar["c"], "index_sl": sl, "index_target": tgt,
                             "strength": sc,
                             "conditions": [{"tf": "5m", "a": x["name"], "op": "votes", "b": side, "a_val": x["detail"],
                                             "b_val": None, "pass": x["vote"] == side} for x in sc["items"]]})
        if sum(not h.get("late") for h in hits) > 1:
            hits = self.prioritise(series[etf].c, entry_idx, hits)
        if late:
            for h in hits:
                h["late"] = True
                h.setdefault("watch_why", f"after the {datetime.fromtimestamp(0).replace(hour=last_end[0], minute=last_end[1]).strftime('%H:%M')} entry window")
        return hits

    @staticmethod
    def prioritise(c: list[dict], i: int, hits: list[dict]) -> list[dict]:
        """Only one trade can be open (user, 2026-12-15): when several setups fire on the same candle, the desk takes the
        first. Order: with the day's trend (9:15 open → this close) first, then the opening scalp (its own window)
        before S05, then the rules' order."""
        d = ist_date(c[i]["t"])
        k = i
        while k > 0 and ist_date(c[k - 1]["t"]) == d:
            k -= 1
        net = c[i]["c"] - c[k]["o"]
        trend = "CE" if net > 0 else "PE" if net < 0 else None
        order = sorted(range(len(hits)), key=lambda n: (bool(hits[n].get("late")), hits[n]["side"] != trend,
                                                      not hits[n].get("scalp"), n))
        out = [hits[n] for n in order]
        if len({h["setup"] for h in out if not h.get("late")}) > 1:
            out[0]["priority_why"] = (f"picked first of {len(out)} setups on this candle: NIFTY {net:+.0f} since 9:15"
                                      f" ({'with' if out[0]['side'] == trend else 'against'} the day's trend)"
                                      + (", opening scalp window" if out[0].get("scalp") else ""))
        return out

    @staticmethod
    def _val(s: Series, operand, i: int):
        if operand is None:
            return 0.0, 0.0
        if isinstance(operand, (int, float)):
            return float(operand), float(operand)
        arr = s.get(str(operand))
        return arr[i], arr[i - 1] if i else None

    def price_action(self, series: dict, entry_idx: int, side: str) -> dict:
        """User, 2026-12-09 (price action first). Tested on 60 days (research/pa1m.py): 77% → 88%, losses 9 → 3.
        1. the 5-min entry candle closes in the top `min_close_pos` of its range (bottom for a PUT): no big wick against;
        2. its last 3 one-minute candles moved with the trade (net ≥ 0). Skipped if the 1-min candles aren't there."""
        pa = self.cfg.get("price_action", {})
        etf = self.cfg["entry_timeframe"]
        b = series[etf].c[entry_idx]
        sg = 1 if side == "CE" else -1
        rng = b["h"] - b["l"]
        pos = ((b["c"] - b["l"]) if sg == 1 else (b["h"] - b["c"])) / rng if rng > 0 else 0.0
        need = float(pa.get("min_close_pos", 0.7))
        t_end = b["t"] + TF_SECONDS[etf]
        n = int(pa.get("one_min_candles", 3))
        m1 = [x for x in (series["1m"].c if "1m" in series else []) if t_end - 60 * n <= x["t"] < t_end]
        net = sg * (m1[-1]["c"] - m1[0]["o"]) if len(m1) == n else None
        why = []
        if pos < need:
            why.append(f"entry candle closed at {pos:.0%} of its range {'from the low' if sg == 1 else 'from the high'} "
                       f"(need ≥ {need:.0%}: wick against the trade)")
        if net is not None and net < 0:
            why.append(f"last {n} one-minute candles moved {abs(net):.2f} pts against the trade")
        return {"ok": not why, "close_pos": round(pos, 2), "net_1m": None if net is None else round(net, 1),
                "why": "; ".join(why), "has_1m": net is not None}

    def latest(self, candles: dict[str, list[dict]], now: float) -> tuple[int | None, list[dict], dict]:
        """Evaluate on the most recent closed entry candle. Returns (idx, hits, snapshot)."""
        series = {tf: Series(c, self.cfg) for tf, c in candles.items()}
        etf = self.cfg["entry_timeframe"]
        idx = self._index_at(candles[etf], etf, int(now))
        if idx is None:
            return None, [], {}
        hits = self.evaluate_at(series, idx, observe=True)
        # condition snapshot for every setup (for the "how close are we" panel)
        snap = {}
        for setup in self.cfg.get("setups", []):
            if setup.get("enabled", True) is False:
                continue
            one = Engine({**self.cfg, "setups": [setup], "session": {"no_entry_before": "00:00", "no_entry_after": "23:59"}})
            bar = candles[etf][idx]
            res = []
            t_end = bar["t"] + TF_SECONDS[etf]
            vt = setup.get("votes")
            if vt and "15m" in series:  # indicator setup: the vote count is its first condition
                sc = strength.score(series, idx, self.cfg)
                me, other = (sc["core_CE"], sc["core_PE"]) if setup["side"] == "CE" else (sc["core_PE"], sc["core_CE"])
                res.append({"tf": "5m", "a": f"indicators for {setup['side']}", "op": "gte", "b": vt.get("need", 9),
                            "a_val": me, "b_val": vt.get("need", 9),
                            "pass": me >= vt.get("need", 9) and other <= vt.get("max_opposite", 1)})
            for cond in setup.get("all", []):
                tf = cond["tf"]
                i = None if tf not in candles else idx if tf == etf else one._index_at(candles[tf], tf, t_end)
                if i is None or i < 1:
                    res.append({**cond, "pass": False})
                    continue
                a, pa = one._val(series[tf], cond["a"], i)
                b, pb = one._val(series[tf], cond.get("b"), i)
                p = a is not None and b is not None and OPS[cond["op"]](a, b, pa, pb)
                res.append({**cond, "a_val": _r(a), "b_val": _r(b), "pass": bool(p)})
            snap[setup["id"]] = {"side": setup["side"], "conditions": res,
                                 "passed": sum(r["pass"] for r in res if not r.get("optional")),
                                 "total": sum(not r.get("optional") for r in res)}
        if self.cfg.get("strength", {}).get("enabled", True) and "15m" in series:
            snap["strength"] = strength.score(series, idx, self.cfg)
            snap["strength"]["bias"] = self.day_bias(series, idx)  # None before 9:30
        return idx, hits, snap

    def blockers(self, series: dict[str, Series]) -> dict:
        """On in-session bars where a setup missed by exactly ONE condition, which condition was it?"""
        etf = self.cfg["entry_timeframe"]
        out: dict = {}
        loose = Engine({**self.cfg})
        for i in range(1, len(series[etf].c)):
            bar = series[etf].c[i]
            t_end = bar["t"] + TF_SECONDS[etf]
            ct = datetime.fromtimestamp(t_end, IST)
            sess = self.cfg.get("session", {})
            if not (_hhmm(sess.get("no_entry_before", "09:15")) <= (ct.hour, ct.minute) <= _hhmm(sess.get("no_entry_after", "15:00"))):
                continue
            for setup in self.cfg.get("setups", []):
                if setup.get("enabled", True) is False:
                    continue
                fails = []
                for cond in setup.get("all", []):
                    if cond.get("optional"):
                        continue
                    tf = cond["tf"]
                    j = None if tf not in series else i if tf == etf else loose._index_at(series[tf].c, tf, t_end)
                    if j is None or j < 1:
                        fails.append(cond)
                        continue
                    a, pa = loose._val(series[tf], cond["a"], j)
                    b, pb = loose._val(series[tf], cond.get("b"), j)
                    if not (a is not None and b is not None and OPS[cond["op"]](a, b, pa, pb)):
                        fails.append(cond)
                if len(fails) == 1:
                    f = fails[0]
                    k = f"{setup['id']}: {f['tf']} {f['a']} {f['op']} {f.get('b', '')}".strip()
                    out[k] = out.get(k, 0) + 1
        return dict(sorted(out.items(), key=lambda x: -x[1]))

    def backtest(self, candles: dict[str, list[dict]]) -> dict:
        series = {tf: Series(c, self.cfg) for tf, c in candles.items()}
        etf = self.cfg["entry_timeframe"]
        ex = self.cfg.get("exits", {})
        bars = candles[etf]
        trades, busy_until, last_entry_t = [], -1, None
        gap = self.cfg.get("backtest", {}).get("min_minutes_between_trades", 0) * 60
        per_day = self.cfg.get("backtest", {}).get("max_trades_per_day", 99)
        day_count: dict = {}
        for i in range(1, len(bars)):
            if i <= busy_until:
                continue
            d = ist_date(bars[i]["t"])
            if day_count.get(d, 0) >= per_day or (last_entry_t and bars[i]["t"] - last_entry_t < gap):
                continue
            for h in self.evaluate_at(series, i):
                sign = 1 if h["side"] == "CE" else -1
                entry = bars[i]["c"]
                result, exit_px, j = "eod", entry, i
                for j in range(i + 1, len(bars)):
                    if ist_date(bars[j]["t"]) != d:
                        j -= 1
                        break
                    reason, px = exit_check(bars, i, j, h["side"], h["index_sl"], h["index_target"], ex)
                    exit_px = bars[j]["c"]
                    if reason:
                        result, exit_px = reason, px
                        break
                trades.append({"setup": h["setup"], "side": h["side"], "entry_time": h["close_time"],
                               "entry": entry, "sl": h["index_sl"], "target": h["index_target"],
                               "exit": round(exit_px, 2), "result": result,
                               "index_points": round(sign * (exit_px - entry), 2)})
                busy_until, last_entry_t = j, bars[i]["t"]
                day_count[d] = day_count.get(d, 0) + 1
                break
        pts = [t["index_points"] for t in trades]
        wins = [p for p in pts if p > 0]
        return {"trades": trades, "blockers": self.blockers(series), "count": len(trades), "wins": len(wins),
                "win_rate": round(100 * len(wins) / len(trades), 1) if trades else None,
                "net_index_points": round(sum(pts), 2)}


def levels(bars: list[dict], i: int, side: str, ex: dict) -> tuple[float, float]:
    """Stop and target in index points.

    Stop (rule 9): `sl_buffer_points` BEYOND support/resistance. Until Groww's option chain gives
    max-OI support/resistance, support = lowest low of the last `swing_lookback` bars (resistance = highest high).
    Stop distance is clamped to [min_sl_points, max_sl_points] so it is never too tight.
    Target (rule 20): `index_target_points` (≈ 20 premium points at ~0.5 delta).
    """
    sign = 1 if side == "CE" else -1
    entry = bars[i]["c"]
    if ex.get("mode") == "fixed":  # tested setups: fixed NIFTY-point stop and target
        tp = ex.get("index_move_for_target", 28) if ex.get("target_on") == "premium" else ex.get("index_target_points", 20)
        return (round(entry - sign * ex.get("index_sl_points", 25), 2), round(entry + sign * tp, 2))
    lb = bars[max(0, i - ex.get("swing_lookback", 6) + 1): i + 1]
    buf = ex.get("sl_buffer_points", 10)
    sl = (min(b["l"] for b in lb) - buf) if sign > 0 else (max(b["h"] for b in lb) + buf)
    dist = abs(entry - sl)
    dist = min(max(dist, ex.get("min_sl_points", 15)), ex.get("max_sl_points", 40))
    sl = entry - sign * dist
    tgt = entry + sign * ex.get("index_target_points", 40)
    return round(sl, 2), round(tgt, 2)


def exit_check(bars: list[dict], entry_i: int, j: int, side: str, sl: float, tgt: float, ex: dict):
    """Exit rules evaluated on CLOSED bar j after entry at bar entry_i. Returns (reason, price) or (None, None).

    Order: stop / target (intrabar), then rule 10 on the close: opposite candle whose body engulfs the
    previous candle's body, or N consecutive opposite candles, then square-off time.
    """
    sign = 1 if side == "CE" else -1
    b = bars[j]
    if (sign > 0 and b["l"] <= sl) or (sign < 0 and b["h"] >= sl):
        return "sl", sl
    if (sign > 0 and b["h"] >= tgt) or (sign < 0 and b["l"] <= tgt):
        return "target", tgt
    opposite = (lambda k: bars[k]["c"] < bars[k]["o"]) if sign > 0 else (lambda k: bars[k]["c"] > bars[k]["o"])
    if ex.get("engulfing_exit", True) and opposite(j) and j - 1 >= entry_i and body_engulfs(bars[j - 1], b):
        return "engulfing", b["c"]
    n = ex.get("opposite_candles_exit", 2)
    if n and j - entry_i >= n and all(opposite(k) for k in range(j - n + 1, j + 1)):
        return f"{n}_opposite", b["c"]
    sq = ex.get("square_off", "15:20").split(":")
    if datetime.fromtimestamp(b["t"] + 300, IST).time() >= datetime.strptime(":".join(sq), "%H:%M").time():
        return "square_off", b["c"]
    return None, None


def _r(v):
    return round(v, 2) if isinstance(v, float) else v
