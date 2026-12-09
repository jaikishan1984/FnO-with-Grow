"""Research 2026-12-09 (user): strike at most 200 pts ITM. +20 option pts then needs (Black-Scholes, IV 14%):
Wed/Thu ~29, Fri ~28, Mon ~24, Tue (expiry) ~20 NIFTY pts. Re-test the rules with that day-specific target vs −25 stop."""
import json, sys
sys.path.insert(0, ".")
src = open("research/compare90.py").read()
exec(src.split("for name, m in C.items():")[0])   # builds rows, sim helpers, masks C
from datetime import date
NEED = {2: 29, 3: 29, 4: 28, 0: 24, 1: 20, 5: 28, 6: 28}          # weekday → NIFTY pts for +20 option pts at 200 ITM
d5 = json.load(open("data/research/candles_90d.json"))["5m"]
from app.indicators import ist_date
from datetime import datetime
def hm(t): x = datetime.fromtimestamp(t, IST); return x.hour * 60 + x.minute
def out(r):
    tgt = NEED[date.fromisoformat(r["day"]).weekday()]
    sg = 1 if r["side"] == "CE" else -1; e = r["c"]; i = r["i"]
    for j in range(i + 1, len(d5)):
        x = d5[j]
        if ist_date(x["t"]) != ist_date(d5[i]["t"]) or hm(x["t"]) >= 15 * 60 + 15: return "open", j - 1, tgt
        if sg * (e - (x["l"] if sg == 1 else x["h"])) >= 25: return "sl", j, tgt
        if sg * ((x["h"] if sg == 1 else x["l"]) - e) >= tgt: return "tgt", j, tgt
    return "open", len(d5) - 1, tgt
for r in rows:
    r["oD"], r["xD"], r["tD"] = out(r)
C["P1 or P3"] = C["P1 trend dip: RSI strong but cooling, counter candle"] | C["P3 trend pullback, Supertrend, small candle"]
print("Win = +20 OPTION pts at a strike ≤ 200 ITM (NIFTY Wed/Thu +29, Fri +28, Mon +24, Tue +20) before NIFTY −25\n")
for name, m in C.items():
    w, l, o, dd, p = sim(m, "D"); n = w + l + o
    blk = []
    for b in blocks:
        bm = sum(1 << k for k, r in enumerate(rows) if r["day"] in b)
        bw, bl, bo, _, _ = sim(m & bm, "D"); blk.append(f"{100*bw/max(bw+bl+bo,1):.0f}%")
    # by weekday
    wd = {}
    mm = m; busy = -1; per = {}
    while mm:
        low = mm & -mm; k = low.bit_length() - 1; mm ^= low; r = rows[k]
        if r["i"] <= busy or per.get(r["day"], 0) >= 3: continue
        per[r["day"]] = per.get(r["day"], 0) + 1; busy = r["xD"]
        x = wd.setdefault("MonTueWedThuFriSatSun"[date.fromisoformat(r["day"]).weekday()*3:][:3], [0, 0]); x[0] += r["oD"] == "tgt"; x[1] += 1
    print(f"{name:52s} {w}/{n} = {100*w/max(n,1):.0f}%  lost {l}  per-month {' / '.join(blk)}  | " +
          "  ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(wd.items(), key=lambda kv: 'MonTueWedThuFriSatSun'.index(kv[0]))))
