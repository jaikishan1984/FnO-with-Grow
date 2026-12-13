import pickle, sys
sys.path.insert(0, ".")
from research.s05.combos import FAMS, FILTS
from research.s05.outcomes import pack_name
D = "data/research/s05/"
R = pickle.load(open(D + "combos.pkl", "rb")); PK = pickle.load(open(D + "outcomes.pkl", "rb"))["packs"]
def name(r):
    f = "+".join(x for k, x in enumerate(FAMS) if r[0] >> k & 1); fl = ",".join(x for k, x in enumerate(FILTS) if r[1] >> k & 1) or "none"
    return f"{f} | {fl} | {'1/day' if r[2] else 'all'} | {pack_name(PK[r[3]])}"
def show(r, tag=""):
    mp = sum(v > 0 for v in r[12])
    print(f"{tag:28s} {name(r):58s} tr {r[4]:4d} tg {r[5]:4d} ({r[5]/r[4]:.0%}) trl {r[7]:3d} net {r[9]:8,d} dd {r[11]:8,d} mo+ {mp}/7 h1 {r[13]:7,d} h2 {r[14]:7,d} months {r[12]}")
cur = next(r for r in R if r[0] == 63 and r[1] == 1 and r[2] == 0 and PK[r[3]] == (25, 25, "chart"))
show(cur, "CURRENT DESK")
print("combos", len(R), "profitable", sum(r[9] > 0 for r in R), "all 7 months +", sum(all(v > 0 for v in r[12]) for r in R))
for key, tag in [(lambda r: r[9], "most net"), (lambda r: r[5], "most targets"), (lambda r: r[5] / r[4] if r[4] >= 135 else 0, "best tgt% >=135 tr"),
                 (lambda r: r[9] if all(v > 0 for v in r[12]) else -1e9, "most net, 7/7 months"),
                 (lambda r: r[9] / max(1, -r[11]) if r[4] >= 100 else 0, "net/dd (>=100 tr)")]:
    for r in sorted(R, key=key, reverse=True)[:4]:
        show(r, tag)
