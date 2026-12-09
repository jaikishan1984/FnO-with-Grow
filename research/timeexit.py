"""Research 2026-12-09 (user): (1) exit after N candles if neither target nor stop hit;
(2) but keep holding while the entry candle's body is not fully covered by a later candle (close beyond its open).
Option points from NIFTY move: +20 at MV-up, −20 at MV-down (per weekday, Black-Scholes), linear in between, no theta."""
import sys
sys.argv = ["x"]
exec(open("research/experience.py").read().split("print(\"\\nCHOPPY")[0].replace('report("v6 now', '#'))
m_, n_ = skip_days(lambda v: v["eff"] < 0.35)
mask = base & ~(m_ & after1030)
from datetime import date

def exit_(r, N, hold_engulf):
    _, up, dn, _ = MV[date.fromisoformat(r["day"]).weekday()]
    sg = 1 if r["side"] == "CE" else -1; i = r["i"]; e = c5[i]["c"]; eo = c5[i]["o"]
    for j in range(i + 1, len(c5)):
        x = c5[j]
        if ist_date(x["t"]) != ist_date(c5[i]["t"]) or hm(x["t"]) >= 915:
            mv = sg * (c5[j - 1]["c"] - e); return "eod", j - 1, 20 * mv / (up if mv > 0 else dn)
        if sg * (e - (x["l"] if sg == 1 else x["h"])) >= dn: return "sl", j, -20
        if sg * ((x["h"] if sg == 1 else x["l"]) - e) >= up: return "tgt", j, 20
        k = j - i
        if N and k >= N:
            covered = any(sg * (c5[m]["c"] - eo) < 0 for m in range(i + 1, j + 1))
            if not hold_engulf or covered:
                mv = sg * (x["c"] - e); return "time", j, 20 * mv / (up if mv > 0 else dn)
    return "eod", len(c5) - 1, 0

def run(N, hold, label):
    busy = -1; per = {}; res = []; m = mask
    while m:
        low = m & -m; k = low.bit_length() - 1; m ^= low; r = rows[k]
        if r["i"] <= busy or per.get(r["day"], 0) >= 3: continue
        o, j, pts = exit_(r, N, hold); busy = j; per[r["day"]] = per.get(r["day"], 0) + 1; res.append((r, o, pts))
    t = sum(o == "tgt" for _, o, _ in res); s = sum(o == "sl" for _, o, _ in res)
    tm = [p for _, o, p in res if o in ("time", "eod")]
    tot = sum(p for _, _, p in res)
    blk = []
    for b in blocks:
        xs = [(o, p) for r, o, p in res if r["day"] in b]
        blk.append(f"{sum(o=='tgt' for o,_ in xs)}/{len(xs)} {sum(p for _,p in xs):+.0f}")
    print(f"{label:46s} {len(res):3d} trades | target {t} ({100*t/len(res):.0f}%) stop {s} ({100*s/len(res):.0f}%) "
          f"time-exit {len(tm)} avg {sum(tm)/max(len(tm),1):+.1f} | net {tot:+.0f} opt pts ({tot/len(res):+.1f}/trade) | months {' | '.join(blk)}")

run(0, False, "current (target / stop / 15:15 only)")
for N in (3, 4, 5, 6):
    run(N, False, f"exit after {N} candles ({N*5} min)")
for N in (3, 4, 5, 6):
    run(N, True, f"after {N} candles, hold while entry body not covered")

print("\n--- how many candles did trades take (current rules) ---")
busy = -1; per = {}; m = mask; dur = {"tgt": [], "sl": []}
while m:
    low = m & -m; k = low.bit_length() - 1; m ^= low; r = rows[k]
    if r["i"] <= busy or per.get(r["day"], 0) >= 3: continue
    o, j, _ = exit_(r, 0, False); busy = j; per[r["day"]] = per.get(r["day"], 0) + 1
    if o in dur: dur[o].append(j - r["i"])
for o, xs in dur.items():
    xs.sort(); print(f"  {o}: {len(xs)} trades, candles {xs}")
    for N in (4, 6, 8, 12): print(f"     within {N} candles ({N*5} min): {sum(x <= N for x in xs)}")

print("\n--- flat-premium exit: after N candles exit ONLY if option pts within ±F of entry ---")
def exit_flat(r, N, F, hold):
    _, up, dn, _ = MV[date.fromisoformat(r["day"]).weekday()]
    sg = 1 if r["side"] == "CE" else -1; i = r["i"]; e = c5[i]["c"]; eo = c5[i]["o"]
    for j in range(i + 1, len(c5)):
        x = c5[j]
        if ist_date(x["t"]) != ist_date(c5[i]["t"]) or hm(x["t"]) >= 915:
            mv = sg * (c5[j - 1]["c"] - e); return "eod", j - 1, 20 * mv / (up if mv > 0 else dn)
        if sg * (e - (x["l"] if sg == 1 else x["h"])) >= dn: return "sl", j, -20
        if sg * ((x["h"] if sg == 1 else x["l"]) - e) >= up: return "tgt", j, 20
        if j - i >= N:
            mv = sg * (x["c"] - e); pts = 20 * mv / (up if mv > 0 else dn)
            covered = any(sg * (c5[q]["c"] - eo) < 0 for q in range(i + 1, j + 1))
            if abs(pts) <= F and (not hold or covered): return "time", j, pts
    return "eod", len(c5) - 1, 0
for N in (4, 5, 6):
    for F in (3, 5):
        for hold in (False, True):
            exit_ = lambda r, N_, h_, N=N, F=F, hold=hold: exit_flat(r, N, F, hold)
            run(1, hold, f"flat ±{F} after {N} candles{' + body hold' if hold else ''}")
