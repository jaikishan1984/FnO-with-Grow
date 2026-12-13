"""The unmodified config/rules.yaml (room inside every setup) vs the study's hits with the RM flag: same candles?"""
import json, pickle, sys, yaml
sys.path.insert(0, ".")
import research.s05.gen as g   # installs the bisect _index_at
from app import rules as R
from app.indicators import ist_date
D = "data/research/s05/"
C = json.load(open(D + "candles.json")); P = pickle.load(open(D + "cands.pkl", "rb"))
c5 = C["5m"]; fut = C["fut5m"]
f5 = [{**b, "v": 1.0} for b in c5 if b["t"] < fut[0]["t"]] + fut
cfg = yaml.safe_load(open("config/rules.yaml")); cfg["strength"]["enabled"] = False
cfg["price_action"]["enabled"] = False; cfg["choppy_day"]["enabled"] = False
eng = R.Engine(cfg); S = {"5m": R.Series(c5, cfg), "15m": R.Series(C["15m"], cfg), "fut5m": R.Series(f5, cfg)}
desk = {(i, h["setup"]) for i, b in enumerate(c5) if g.START <= ist_date(b["t"]) <= g.END for h in eng.evaluate_at(S, i)}
study = {(c["i"], c["setup"]) for c in P["cands"] if c["RM"]}
print("desk engine hits", len(desk), "· study RM hits", len(study), "· only desk", len(desk - study), "· only study", len(study - desk),
      "· candles", len({i for i, _ in desk}))
