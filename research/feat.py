"""Build one feature row per closed 5m bar (09:20–12:15) with outcomes for +20 pts before various stops."""
import json, sys, pickle
from datetime import datetime
sys.path.insert(0, ".")
from app.rules import Series
from app import strength
from app.indicators import IST, ist_date
import yaml
cfg = yaml.safe_load(open("config/rules.yaml"))
d = json.load(open("data/research/candles_89d.json"))
s = {k: Series(v, cfg) for k, v in d.items()}
c5 = d["5m"]
fut_idx = {b["t"]: i for i, b in enumerate(d["fut5m"])}
g = s["5m"].get
for n in ("ema_9", "ema_15", "ema_20", "rsi_14", "atr_14", "macd_hist", "adx", "pdi", "mdi", "supertrend_dir", "opening_signal",
          "prev_day_high", "prev_day_low", "cpr_tc", "cpr_bc", "orb_high", "orb_low"):
    g(n)
fv, fr = s["fut5m"].get("vwap"), s["fut5m"].get("vol_ratio")
rows = []
for i in range(30, len(c5)):
    b = c5[i]
    te = datetime.fromtimestamp(b["t"] + 300, IST)
    hm = te.hour * 60 + te.minute
    if not (9 * 60 + 20 <= hm <= 12 * 60 + 15):
        continue
    day = ist_date(b["t"])
    sc = strength.score(s, i, cfg)
    entry = b["c"]
    # future path until 15:15 same day
    path = [c5[j] for j in range(i + 1, len(c5)) if ist_date(c5[j]["t"]) == day and
            datetime.fromtimestamp(c5[j]["t"], IST).hour * 60 + datetime.fromtimestamp(c5[j]["t"], IST).minute < 15 * 60 + 15]
    out = {}
    for side, sg in (("CE", 1), ("PE", -1)):
        mfe = 0; res = {}
        for tgt in (20, 25):
            for sl in (15, 20, 25, 30, 40):
                r = "open"
                for k, x in enumerate(path):
                    fav = (x["h"] - entry) if sg == 1 else (entry - x["l"])
                    adv = (entry - x["l"]) if sg == 1 else (x["h"] - entry)
                    if adv >= sl:
                        r = "sl"; break
                    if fav >= tgt:
                        r = "tgt"; break
                res[(tgt, sl)] = r
        out[side] = res
    k = fut_idx.get(b["t"])
    row = dict(i=i, t=b["t"], day=str(day), hm=hm, c=entry, o=b["o"], h=b["h"], l=b["l"],
               ce=sc["CE"], pe=sc["PE"], votes={x["name"]: x["vote"] for x in sc["items"]},
               out=out, vwap=fv[k] if k is not None else None, fc=d["fut5m"][k]["c"] if k is not None else None,
               vr=fr[k] if k is not None else None,
               **{n: s["5m"].get(n)[i] for n in ("ema_9", "ema_15", "ema_20", "rsi_14", "atr_14", "macd_hist", "adx", "pdi", "mdi",
                                                    "supertrend_dir", "opening_signal", "prev_day_high", "prev_day_low", "cpr_tc", "cpr_bc", "orb_high", "orb_low")},
               prev={n: s["5m"].get(n)[i - 1] for n in ("ema_9", "ema_15", "ema_20", "rsi_14", "macd_hist", "adx")},
               pc=c5[i - 1]["c"], pl=c5[i - 1]["l"], ph=c5[i - 1]["h"], po=c5[i - 1]["o"])
    rows.append(row)
pickle.dump(rows, open("data/research/rows.pkl", "wb"))
days = sorted({r["day"] for r in rows})
print(len(rows), "bars", len(days), "days")
# base rates
for side in ("CE", "PE"):
    for key in ((20, 20), (20, 30), (20, 40), (25, 30)):
        n = len(rows); w = sum(r["out"][side][key] == "tgt" for r in rows)
        print("base", side, key, f"{w}/{n} = {100*w/n:.0f}%")
