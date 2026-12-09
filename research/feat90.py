"""Research 2026-12-09 (user): one row per closed 5m NIFTY candle, 09:20–15:00, per side (CE/PE), ~30 indicators
oriented so that "positive = in favour of this side", plus the outcome NIFTY +28 / +20 before −25 (until 15:15).
Data: Groww 5m index (61 days, Groww keeps 90 calendar days) + near-month futures 5m (VWAP/volume, from 30 Sep).
Output: data/research/rows90.pkl"""
import json, pickle, sys
from datetime import datetime
sys.path.insert(0, ".")
import yaml
from app.rules import Series, Engine
from app.indicators import IST, ist_date

cfg = yaml.safe_load(open("config/rules.yaml"))
d = json.load(open("data/research/candles_90d.json"))
c5, fut = d["5m"], d["fut5m"]
S5, SF = Series(c5, cfg), Series(fut, cfg)
S15 = Series(d["15m"], cfg)
g = S5.get
E9, E15, E20, E50 = g("ema_9"), g("ema_15"), g("ema_20"), g("ema_50")
RSI, RSI7, ATR = g("rsi_14"), g("rsi_7"), g("atr_14")
ADX, PDI, MDI, ST, MACD = g("adx"), g("pdi"), g("mdi"), g("supertrend_dir"), g("macd_hist")
ORBH, ORBL, PDH, PDL = g("orb_high"), g("orb_low"), g("prev_day_high"), g("prev_day_low")
RUP, RDN, PB = g("room_up"), g("room_down"), g("pullback")
FV, FR = SF.get("vwap"), SF.get("vol_ratio")
fidx = {b["t"]: i for i, b in enumerate(fut)}
eng = Engine(cfg)
ser = {"5m": S5, "15m": S15, "fut5m": SF}


def hm(t):
    x = datetime.fromtimestamp(t, IST)
    return x.hour * 60 + x.minute


day_of = [ist_date(b["t"]) for b in c5]
day_start, day_prev_close = {}, {}
for i, dd in enumerate(day_of):
    if dd not in day_start:
        day_start[dd] = i
        day_prev_close[dd] = c5[i - 1]["c"] if i else None
days = sorted(day_start)


def outcome(i, sg, tgt, sl=25):
    e = c5[i]["c"]
    for j in range(i + 1, len(c5)):
        x = c5[j]
        if day_of[j] != day_of[i] or hm(x["t"]) >= 15 * 60 + 15:
            return "open", j - 1, sg * (c5[j - 1]["c"] - e)
        fav = sg * ((x["h"] if sg == 1 else x["l"]) - e)
        adv = sg * (e - (x["l"] if sg == 1 else x["h"]))
        if adv >= sl:
            return "sl", j, -sl
        if fav >= tgt:
            return "tgt", j, tgt
    return "open", len(c5) - 1, 0


rows = []
for i, b in enumerate(c5):
    dd = day_of[i]
    if dd == days[0]:
        continue  # warm-up day
    end = hm(b["t"] + 300)
    if not (9 * 60 + 20 <= end <= 15 * 60):
        continue
    a = ATR[i] or 1
    st = day_start[dd]
    day_hi = max(x["h"] for x in c5[st:i + 1]); day_lo = min(x["l"] for x in c5[st:i + 1])
    k = fidx.get(b["t"])
    bias = (eng.day_bias(ser, i) or {}).get("side")
    for side, sg in (("CE", 1), ("PE", -1)):
        run = 0
        for j in range(i, st - 1, -1):
            if sg * (c5[j]["c"] - c5[j]["o"]) > 0: run += 1
            else: break
        f = {
            "e9_15": sg * (E9[i] - E15[i]) / a, "e15_20": sg * (E15[i] - E20[i]) / a, "e20_50": sg * (E20[i] - E50[i]) / a,
            "slope9": sg * (E9[i] - E9[i - 3]) / a, "slope20": sg * (E20[i] - E20[i - 3]) / a,
            "dist9": sg * (b["c"] - E9[i]) / a, "dist20": sg * (b["c"] - E20[i]) / a,
            "rsi": sg * ((RSI[i] or 50) - 50), "rsi7": sg * ((RSI7[i] or 50) - 50),
            "rsi_slope": sg * ((RSI[i] or 50) - (RSI[i - 2] or 50)),
            "adx": ADX[i] or 0, "adx_slope": (ADX[i] or 0) - (ADX[i - 3] or 0), "di": sg * ((PDI[i] or 0) - (MDI[i] or 0)),
            "st": sg * (ST[i] or 0), "macd": sg * (MACD[i] or 0) / a, "macd_slope": sg * ((MACD[i] or 0) - (MACD[i - 1] or 0)) / a,
            "vwap": (sg * (fut[k]["c"] - FV[k]) / a) if k is not None and FV[k] else None,
            "volr": FR[k] if k is not None else None,
            "orb": (sg * (b["c"] - (ORBH[i] if sg == 1 else ORBL[i])) / a) if ORBH[i] else None,
            "pdl": (sg * (b["c"] - (PDH[i] if sg == 1 else PDL[i])) / a) if PDH[i] else None,
            "room": RUP[i] if sg == 1 else RDN[i],
            "daymove": sg * (b["c"] - c5[st]["o"]) / a,
            "from_ext": ((day_hi - b["c"]) if sg == 1 else (b["c"] - day_lo)) / a,
            "run": run, "body": sg * (b["c"] - b["o"]) / a, "prev_body": sg * (c5[i - 1]["c"] - c5[i - 1]["o"]) / a,
            "range": (b["h"] - b["l"]) / a,
            "pullback": sg * (PB[i] or 0), "hm": end,
            "bias": 0 if not bias else (1 if bias == side else -1),
            "gap": (sg * (c5[st]["o"] - day_prev_close[dd]) / a) if day_prev_close[dd] else 0,
            "atr": a,
        }
        o28 = outcome(i, sg, 28); o20 = outcome(i, sg, 20)
        rows.append({"i": i, "t": b["t"], "day": str(dd), "end": end, "side": side, "c": b["c"], "f": f,
                     "o28": o28[0], "x28": o28[1], "p28": o28[2], "o20": o20[0], "x20": o20[1]})

pickle.dump(rows, open("data/research/rows90.pkl", "wb"))
n = len(rows)
print(n, "rows,", len({r["day"] for r in rows}), "days")
for side in ("CE", "PE"):
    rs = [r for r in rows if r["side"] == side]
    print(side, "base rate +28 before -25:", f"{100*sum(r['o28']=='tgt' for r in rs)/len(rs):.0f}%",
          "| +20 before -25:", f"{100*sum(r['o20']=='tgt' for r in rs)/len(rs):.0f}%")
