"""Research 2026-12-09 (user): price action on 1-minute spot candles just before each 5-min entry.
Does it separate wins from losses for the current rules (P1 strong | P3, choppy filter, ±20 option pts)?"""
import sys, json, bisect
sys.argv = ["x"]
exec(open("research/experience.py").read().split("print(\"\\nCHOPPY")[0].replace('report("v6 now', '#'))
m_, n_ = skip_days(lambda v: v["eff"] < 0.35)
c1 = json.load(open("data/research/candles_1m.json")); T1 = [b["t"] for b in c1]

def trades(mask):
    out = []; busy = -1; per = {}; m = mask
    while m:
        low = m & -m; k = low.bit_length() - 1; m ^= low; r = rows[k]
        if r["i"] <= busy or per.get(r["day"], 0) >= 3: continue
        per[r["day"]] = per.get(r["day"], 0) + 1; busy = r["xV"]; out.append(r)
    return out

def feats(r):
    end = c5[r["i"]]["t"] + 300; sg = 1 if r["side"] == "CE" else -1
    j = bisect.bisect_left(T1, end)          # 1-min candles that closed by the entry
    day = ist_date(c5[r["i"]]["t"])
    b = [x for x in c1[max(0, j - 30):j] if ist_date(x["t"]) == day]
    if len(b) < 15: return None
    def eff(n):
        xs = b[-n:]; net = xs[-1]["c"] - xs[0]["o"]; rng = max(x["h"] for x in xs) - min(x["l"] for x in xs)
        return sg * net / rng if rng else 0
    with_ = lambda n: sum(sg * (x["c"] - x["o"]) > 0 for x in b[-n:])
    flips = lambda n: sum((b[k]["c"] > b[k]["o"]) != (b[k - 1]["c"] > b[k - 1]["o"]) for k in range(len(b) - n + 1, len(b)))
    hh = lambda n: sum(sg * (b[k]["h" if sg == 1 else "l"] - b[k - 1]["h" if sg == 1 else "l"]) > 0 for k in range(len(b) - n + 1, len(b)))
    return {"last1_with": with_(1), "with5": with_(5), "with10": with_(10), "eff5": eff(5), "eff15": eff(15), "eff30": eff(30),
            "flips10": flips(10), "flips20": flips(20), "hh10": hh(10), "net3": sg * (b[-1]["c"] - b[-3]["o"]),
            "close_pos": (lambda x: ((x["c"] - x["l"]) if sg == 1 else (x["h"] - x["c"])) / max(x["h"] - x["l"], .01))(c5[r["i"]])}

for name, mask in (("current rules", base & ~(m_ & after1030)), ("v6 without choppy filter", base)):
    T = [(r, feats(r)) for r in trades(mask)]; T = [x for x in T if x[1]]
    w = lambda xs: f"{sum(r['oV']=='tgt' for r,_ in xs)}/{len(xs)}={100*sum(r['oV']=='tgt' for r,_ in xs)/max(len(xs),1):.0f}%"
    print(f"\n{name}: {len(T)} trades, all {w(T)}")
    for f, ths in (("last1_with", (1,)), ("with5", (2, 3, 4)), ("with10", (4, 5, 6, 7)), ("eff5", (0, .3, .5)),
                   ("eff15", (0, .25, .5)), ("eff30", (0, .25, .5)), ("flips10", (4, 5, 6)), ("flips20", (8, 10, 12)),
                   ("hh10", (3, 4, 5, 6)), ("net3", (0, 5, 10)), ("close_pos", (.5, .7, .8))):
        for th in ths:
            hi = [x for x in T if x[1][f] >= th]; lo = [x for x in T if x[1][f] < th]
            print(f"  {f:10s} ≥{th:<5} {w(hi):14s} | <{th:<5} {w(lo)}")

print("\n--- robustness by 20-day block, as a FILTER (only take trades that pass) ---")
tests = {"entry candle closes in top 30% (close_pos ≥ 0.7)": lambda f: f["close_pos"] >= .7,
         "last 3 one-min candles moved with the trade (net3 ≥ 0)": lambda f: f["net3"] >= 0,
         "net3 ≥ 5": lambda f: f["net3"] >= 5,
         "close_pos ≥ 0.7 AND net3 ≥ 0": lambda f: f["close_pos"] >= .7 and f["net3"] >= 0,
         "close_pos ≥ 0.7 OR net3 ≥ 5": lambda f: f["close_pos"] >= .7 or f["net3"] >= 5,
         "last 1-min candle with the trade": lambda f: f["last1_with"] >= 1}
for name, mask in (("current rules", base & ~(m_ & after1030)), ("v6 without choppy filter", base)):
    T = [(r, feats(r)) for r in trades(mask)]; T = [x for x in T if x[1]]
    print(f"\n{name}")
    def line(lbl, xs):
        wn = sum(r['oV'] == 'tgt' for r, _ in xs); ls = sum(r['oV'] == 'sl' for r, _ in xs)
        blk = " | ".join(f"{sum(r['oV']=='tgt' for r,_ in xs if r['day'] in b)}/{sum(1 for r,_ in xs if r['day'] in b)}" for b in blocks)
        print(f"  {lbl:55s} {wn}/{len(xs)} = {100*wn/len(xs):.0f}%  lost {ls}  net {20*(wn-ls):+d} | {blk}")
    line("all", T)
    for lbl, fn in tests.items():
        line(lbl, [x for x in T if fn(x[1])]); line("   … the ones it would skip", [x for x in T if not fn(x[1])])
