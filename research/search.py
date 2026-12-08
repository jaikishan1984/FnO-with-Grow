import pickle, itertools
rows = pickle.load(open("data/research/rows.pkl", "rb"))
days = sorted({r["day"] for r in rows}); train = set(days[:28]); test = set(days[28:])
def feats(r, side):
    sg = 1 if side == "CE" else -1
    f = {}
    e9, e15, e20 = r["ema_9"], r["ema_15"], r["ema_20"]
    f["align"] = e9 and e15 and e20 and (sg * (e9 - e15) > 0 and sg * (e15 - e20) > 0)
    f["st5"] = r["supertrend_dir"] == sg
    f["vwap"] = r["vwap"] is not None and sg * (r["fc"] - r["vwap"]) > 0
    f["macd"] = r["macd_hist"] is not None and sg * r["macd_hist"] > 0
    f["macd_up"] = r["macd_hist"] is not None and r["prev"]["macd_hist"] is not None and sg * (r["macd_hist"] - r["prev"]["macd_hist"]) > 0
    f["adx20"] = r["adx"] is not None and r["adx"] >= 20 and sg * (r["pdi"] - r["mdi"]) > 0
    f["adx25"] = r["adx"] is not None and r["adx"] >= 25 and sg * (r["pdi"] - r["mdi"]) > 0
    f["adx_rising"] = r["adx"] is not None and r["prev"]["adx"] is not None and r["adx"] > r["prev"]["adx"]
    rsi = r["rsi_14"] or 50
    f["rsi_zone"] = (55 <= rsi <= 72) if sg == 1 else (28 <= rsi <= 45)
    f["rsi50"] = sg * (rsi - 50) > 0
    f["not_ext"] = r["atr_14"] and abs(r["c"] - e20) <= 1.0 * r["atr_14"]
    f["not_ext15"] = r["atr_14"] and abs(r["c"] - e20) <= 1.5 * r["atr_14"]
    f["candle"] = sg * (r["c"] - r["o"]) > 0
    f["pullback"] = (r["pl"] <= e9 + 2 if sg == 1 else r["ph"] >= e9 - 2) and f["candle"] and sg * (r["c"] - (r["ph"] if sg == 1 else r["pl"])) > 0
    f["cpr"] = r["cpr_tc"] is not None and ((r["c"] > r["cpr_tc"]) if sg == 1 else (r["c"] < r["cpr_bc"]))
    f["pdr"] = r["prev_day_high"] is not None and ((r["c"] > r["prev_day_high"]) if sg == 1 else (r["c"] < r["prev_day_low"]))
    f["orb"] = r["orb_high"] is not None and ((r["c"] > r["orb_high"]) if sg == 1 else (r["c"] < r["orb_low"]))
    f["open_sig"] = r["opening_signal"] == sg
    f["vol"] = r["vr"] is not None and r["vr"] >= 1.2
    f["st15"] = r["votes"]["Supertrend 15m"] == side
    f["early"] = r["hm"] <= 11 * 60
    f["score"] = r["ce"] if side == "CE" else r["pe"]
    f["opp"] = r["pe"] if side == "CE" else r["ce"]
    return f
F = {(id(r), side): feats(r, side) for r in rows for side in ("CE", "PE")}
def evaluate(pred, key, dayset, first_only=True):
    w = l = o = 0; sig_days = set()
    per = {}
    for r in rows:
        if r["day"] not in dayset: continue
        for side in ("CE", "PE"):
            f = F[(id(r), side)]
            if pred(f):
                k = (r["day"],)
                if first_only and k in per: continue
                per[k] = 1
                x = r["out"][side][key]
                w += x == "tgt"; l += x == "sl"; o += x == "open"
    n = w + l + o
    tgt, sl = key
    return n, (w / n if n else 0), (w * tgt - l * sl) / n if n else 0
base = ["align", "st5", "st15", "vwap", "macd", "adx20", "rsi50"]
extras = ["adx25", "adx_rising", "rsi_zone", "not_ext", "not_ext15", "candle", "pullback", "cpr", "pdr", "orb", "open_sig", "vol", "macd_up", "early"]
results = []
for key in ((20, 20), (20, 25), (20, 30), (25, 25)):
    for k in range(0, 4):
        for ex in itertools.combinations(extras, k):
            conds = base + list(ex)
            for drop in [None] + base:
                cs = [c for c in conds if c != drop]
                pred = lambda f, cs=cs: all(f[c] for c in cs)
                n, hr, ev = evaluate(pred, key, train)
                if n >= 10:
                    results.append((hr, ev, n, key, tuple(cs)))
results.sort(key=lambda x: (-x[0], -x[1]))
seen = set(); shown = 0
print("TOP on TRAIN (first signal per day), then the same rule on TEST days:")
for hr, ev, n, key, cs in results:
    if (cs, key) in seen: continue
    seen.add((cs, key))
    tn, thr, tev = evaluate(lambda f, cs=cs: all(f[c] for c in cs), key, test)
    print(f"train {hr:.0%} n={n:2d} ev={ev:+.1f}pts | test {thr:.0%} n={tn:2d} ev={tev:+.1f} | tgt/sl {key} | {' + '.join(cs)}")
    shown += 1
    if shown >= 25: break

print("\nROBUST: ranked by the WORSE of train/test hit rate (needs ≥8 train and ≥4 test trades)")
rob = []
seen = set()
for hr, ev, n, key, cs in results:
    if (cs, key) in seen: continue
    seen.add((cs, key))
    tn, thr, tev = evaluate(lambda f, cs=cs: all(f[c] for c in cs), key, test)
    if n >= 8 and tn >= 4:
        an, ahr, aev = evaluate(lambda f, cs=cs: all(f[c] for c in cs), key, set(days))
        rob.append((min(hr, thr), hr, thr, n, tn, ahr, an, aev, key, cs))
rob.sort(key=lambda x: (-x[0], -x[7]))
for x in rob[:15]:
    print(f"worst {x[0]:.0%} | train {x[1]:.0%} n={x[3]} | test {x[2]:.0%} n={x[4]} | ALL 41d {x[5]:.0%} n={x[6]} ev={x[7]:+.1f} | {x[8]} | {' + '.join(x[9])}")
