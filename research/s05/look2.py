import pickle, sys
sys.path.insert(0, ".")
from research.s05.look import name, show, R, PK
def rec(r, h1only=False):
    if h1only:
        n, tg, dd, net, ms = r[20], r[21], r[22], r[13], r[12][:4]
        return n >= 80 and tg / n >= 0.65 and all(v > 0 for v in ms) and net > 0, net / max(1000, -dd)
    ok = r[4] >= 120 and r[5] / r[4] >= 0.65 and all(v > 0 for v in r[12]) and r[13] > 0 and r[14] > 0
    return ok, r[9] / max(1000, -r[11])
full = sorted((r for r in R if rec(r)[0]), key=lambda r: rec(r)[1], reverse=True)
print("full-period rule:", len(full), "qualify")
for r in full[:6]: show(r, f"ret/dd {rec(r)[1]:.1f}")
h1 = sorted((r for r in R if rec(r, True)[0]), key=lambda r: rec(r, True)[1], reverse=True)
print("\nJun–Sep-only rule:", len(h1), "qualify; their Oct–Dec:")
for r in h1[:6]: show(r, f"h1 n{r[20]} {r[21]/r[20]:.0%} dd{r[22]}")
import statistics
print("Oct–Dec of all Jun–Sep qualifiers: median", statistics.median(r[14] for r in h1), "share >0", sum(r[14] > 0 for r in h1) / len(h1))
