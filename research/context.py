"""Research 2026-12-09 (user): label each trade STRONG / WEAK from the last 1h / 2h / 3h of 5-min candles
(trendy = net move ≥ 35% of that window's high–low range; with or against the trade). Does the label separate wins?"""
import sys
sys.argv = ["x"]
exec(open("research/experience.py").read().split("print(\"\\nCHOPPY")[0].replace('report("v6 now', '#'))
day_first = {}
for i, b in enumerate(c5): day_first.setdefault(str(ist_date(b["t"])), i)

def window(i, n, sg):
    st = max(day_first[str(ist_date(c5[i]["t"]))], i - n + 1)
    bars = c5[st:i + 1]
    net = bars[-1]["c"] - bars[0]["o"]; rng = max(b["h"] for b in bars) - min(b["l"] for b in bars)
    eff = abs(net) / rng if rng else 0
    if eff < 0.35: return 0
    return 1 if sg * net > 0 else -1

def ctx(r):
    sg = 1 if r["side"] == "CE" else -1
    return [window(r["i"], n, sg) for n in (12, 24, 36)]

def trades(mask):
    out = []; busy = -1; per = {}; m = mask
    while m:
        low = m & -m; k = low.bit_length() - 1; m ^= low; r = rows[k]
        if r["i"] <= busy or per.get(r["day"], 0) >= 3: continue
        per[r["day"]] = per.get(r["day"], 0) + 1; busy = r["xV"]; out.append(r)
    return out

for name, mask in (("v6 rules, no choppy filter", base), ("current rules (choppy filter on)", None)):
    if mask is None:
        m_, n_ = skip_days(lambda v: v["eff"] < 0.35); mask = base & ~(m_ & after1030)
    T = trades(mask)
    print(f"\n{name}: {len(T)} trades")
    groups = {}
    for r in T:
        c = ctx(r); score = sum(c)
        lab = "STRONG" if score >= 2 else "WEAK" if score <= 0 else "NORMAL"
        g = groups.setdefault(lab, [0, 0, 0]); g[0] += r["oV"] == "tgt"; g[1] += r["oV"] == "sl"; g[2] += 1
        g2 = groups.setdefault(f"  1h {c[0]:+d}", [0, 0, 0]); g2[0] += r["oV"] == "tgt"; g2[1] += r["oV"] == "sl"; g2[2] += 1
    for k in ("STRONG", "NORMAL", "WEAK"):
        if k in groups: w, l, n = groups[k]; print(f"  {k:7s} {w}/{n} = {100*w/n:.0f}% won ({l} lost)")
    for k in sorted(x for x in groups if x.startswith("  1h")):
        w, l, n = groups[k]; print(f"  {k} (last hour with/against/choppy) {w}/{n} = {100*w/n:.0f}%")

print("\n--- direction-free: was the market TRENDING (either way) or CHOPPY before the entry? ---")
def eff_win(i, n):
    st = max(day_first[str(ist_date(c5[i]["t"]))], i - n + 1) if n else day_first[str(ist_date(c5[i]["t"]))]
    bars = c5[st:i + 1]
    net = bars[-1]["c"] - bars[0]["o"]; rng = max(b["h"] for b in bars) - min(b["l"] for b in bars)
    return abs(net) / rng if rng else 0, net
m_, n_ = skip_days(lambda v: v["eff"] < 0.35)
for name, mask in (("v6 no choppy filter", base), ("current rules", base & ~(m_ & after1030))):
    T = trades(mask); print(f"\n{name}: {len(T)} trades")
    for label, n in (("last 1h", 12), ("last 2h", 24), ("last 3h", 36), ("whole day so far", 0)):
        for th in (0.25, 0.35, 0.5):
            hi = [r for r in T if eff_win(r["i"], n)[0] >= th]; lo = [r for r in T if eff_win(r["i"], n)[0] < th]
            f = lambda xs: f"{sum(r['oV']=='tgt' for r in xs)}/{len(xs)} = {100*sum(r['oV']=='tgt' for r in xs)/max(len(xs),1):.0f}%"
            print(f"  {label:16s} trending (≥{th}) {f(hi):14s} | choppy (<{th}) {f(lo)}")
    # count of 'choppy' windows among 1h/2h/3h
    for k in range(4):
        xs = [r for r in T if sum(eff_win(r["i"], n)[0] < 0.35 for n in (12, 24, 36)) == k]
        if xs: print(f"  choppy windows {k}/3: {sum(r['oV']=='tgt' for r in xs)}/{len(xs)} = {100*sum(r['oV']=='tgt' for r in xs)/len(xs):.0f}%")

print("\n--- LABEL: last 1h and whole day so far, trending = net move ≥ 25% of the window's range ---")
def label(r):
    a = eff_win(r["i"], 12)[0] >= 0.25; b = eff_win(r["i"], 0)[0] >= 0.25
    return "STRONG" if a and b else "WEAK" if not a and not b else "NORMAL"
for name, mask in (("v6 no choppy filter", base), ("current rules", base & ~(m_ & after1030))):
    T = trades(mask); print(name)
    for lab in ("STRONG", "NORMAL", "WEAK"):
        xs = [r for r in T if label(r) == lab]
        if xs:
            w = sum(r['oV'] == 'tgt' for r in xs); l = sum(r['oV'] == 'sl' for r in xs)
            blk = []
            for b in blocks:
                ys = [r for r in xs if r["day"] in b]; blk.append(f"{sum(r['oV']=='tgt' for r in ys)}/{len(ys)}")
            print(f"  {lab:7s} {w}/{len(xs)} = {100*w/len(xs):.0f}% won ({l} lost) | by month {' '.join(blk)}")
