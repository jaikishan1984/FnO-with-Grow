"""Research 2026-12-09 (user): exits in OPTION points 1:1 (+20 / −20), strike ATM..200 ITM picked for the fastest
+20 with premium ≤ ₹250, P1's candle must be STRONG (body ≥ 30–35 NIFTY pts). Per weekday the strike and the NIFTY
moves for +20 / −20 option pts come from Black-Scholes (IV 14%, spot 26000, entry ~11:00)."""
import sys
sys.argv = ["x"]
exec(open("research/itm200.py").read().split("from datetime import date")[0])
from datetime import date, datetime
from app.groww_data import _bs
from app.indicators import ist_date
import json
d5 = json.load(open("data/research/candles_90d.json"))["5m"]

def moves(dte, cap=250, spot=26000, iv=.14):
    yrs = (dte * 24 + 4.5) / 24 / 365
    best = None
    for itm in (0, 50, 100, 150, 200):
        k = spot - itm; p0 = _bs(spot, k, yrs, iv, "CE")["price"]
        if p0 > cap: continue
        def need(sgn):
            lo, hi = 0, 300
            for _ in range(40):
                m = (lo + hi) / 2
                ok = _bs(spot + sgn * m, k, yrs, iv, "CE")["price"] - p0
                lo, hi = (lo, m) if (ok >= 20 if sgn > 0 else ok <= -20) else (m, hi)
            return hi
        u, dn = need(1), need(-1)
        if best is None or u < best[1]: best = (itm, u, dn, p0)
    return best
DTE = {2: 6, 3: 5, 4: 4, 0: 1, 1: 0, 5: 3, 6: 2}   # weekday → days to Tuesday expiry
MV = {wd: moves(dte) for wd, dte in DTE.items()}
print("weekday: strike ITM by / NIFTY up for +20 / NIFTY down for −20 / premium")
for wd in (0, 1, 2, 3, 4): print("  ", "MonTueWedThuFri"[wd*3:wd*3+3], [round(x) for x in MV[wd]])

def hm(t): x = datetime.fromtimestamp(t, IST); return x.hour * 60 + x.minute
def out(r):
    _, up, dn, _ = MV[date.fromisoformat(r["day"]).weekday()]
    sg = 1 if r["side"] == "CE" else -1; e = r["c"]; i = r["i"]
    for j in range(i + 1, len(d5)):
        x = d5[j]
        if ist_date(x["t"]) != ist_date(d5[i]["t"]) or hm(x["t"]) >= 915: return "open", j - 1
        if sg * (e - (x["l"] if sg == 1 else x["h"])) >= dn: return "sl", j
        if sg * ((x["h"] if sg == 1 else x["l"]) - e) >= up: return "tgt", j
    return "open", len(d5) - 1
for r in rows: r["oV"], r["xV"] = out(r)

body_pts = {}
for k, r in enumerate(rows): body_pts[k] = r["f"]["body"] * r["f"]["atr"]
def BODY(lo=None, hi=None):
    m = 0
    for k in range(len(rows)):
        b = body_pts[k]
        if (lo is None or b >= lo) and (hi is None or b <= hi): m |= 1 << k
    return m
def W(lo, hi): return cond_mask("hm", ">=", lo) & cond_mask("hm", "<=", hi)
win = W(575, 840)
P1core = M(("rsi", ">=", 12.98), ("rsi_slope", "<=", -1.45), ("macd", "<=", 0.21))
P1old = P1core & M(("run", "<=", 0))
P3 = C["P3 trend pullback, Supertrend, small candle"]
V = {
  "P1 old (counter candle) | P3": P1old | P3,
  "P1 strong WITH-trend candle ≥30 | P3": (P1core & BODY(30)) | P3,
  "P1 strong WITH-trend candle ≥35 | P3": (P1core & BODY(35)) | P3,
  "P1 strong COUNTER candle ≥30 | P3": (P1core & BODY(None, -30)) | P3,
  "P1 strong COUNTER candle ≥35 | P3": (P1core & BODY(None, -35)) | P3,
  "P3 only": P3,
  "P1 old only": P1old,
  "P1 strong with-trend ≥30 only": P1core & BODY(30),
  "P1 strong counter ≥30 only": P1core & BODY(None, -30),
}
print("\nWin = +20 option pts before −20 option pts (1:1), strike per weekday above, entries 9:35–14:00, every day")
for n, m in V.items():
    mm = m & win
    a, l, o, dd, _ = sim(mm, "V"); t = a + l + o
    blk = [sim(mm & sum(1 << k for k, r in enumerate(rows) if r["day"] in b), "V") for b in blocks]
    print(f"{n:40s} {a}/{t} = {100*a/max(t,1):.0f}%  lost {l} open {o}  days {dd}/60 | months " +
          " / ".join(f"{100*x[0]/max(x[0]+x[1]+x[2],1):.0f}%" for x in blk) + f" | net ≈ {(a-l)*20:+d} option pts")
