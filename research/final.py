exec(open("research/search.py").read().split("base = [")[0])
A = ["align", "st5", "st15", "vwap", "macd", "adx25", "rsi_zone", "pullback"]
B = ["align", "st15", "vwap", "macd", "adx25", "not_ext15", "orb"]
user = None
def user_rule(r, side):
    sg = 1 if side == "CE" else -1
    f = F[(id(r), side)]
    return r["opening_signal"] == sg and f["st5"] and f["st15"] and sg * (r["c"] - r["ema_20"]) > 0 and sg * (r["ema_9"] - r["ema_15"]) > 0 and f["rsi50"] and sg * (r["rsi_14"] - r["prev"]["rsi_14"]) > 0
def run(name, which, key, first=True, upto=12*60+15):
    w = l = o = 0; per = set(); trades = []
    for r in rows:
        if r["hm"] > upto: continue
        for side in ("CE", "PE"):
            f = F[(id(r), side)]
            ok = which(r, side, f)
            if not ok: continue
            if first and r["day"] in per: continue
            per.add(r["day"])
            x = r["out"][side][key]; trades.append((r["day"], r["hm"], side, x))
            w += x == "tgt"; l += x == "sl"; o += x == "open"
    n = w + l + o
    print(f"{name:42s} tgt/sl {key}: {w}/{n} = {100*w/max(n,1):.0f}%  (sl {l}, neither {o})  days traded {len(per)}/41  ev/trade {(w*key[0]-l*key[1])/max(n,1):+.1f} pts")
    return trades
for key in ((20, 20), (20, 25), (25, 25)):
    run("YOUR 7 RULES (relaxed EMA), 9:20-12:15", lambda r, s, f: user_rule(r, s), key)
    run("Strength meter ≥9/12, opp ≤3", lambda r, s, f: f["score"] >= 9 and f["opp"] <= 3, key)
    run("A trend pullback", lambda r, s, f: all(f[c] for c in A), key)
    run("B opening-range trend breakout", lambda r, s, f: all(f[c] for c in B), key)
    t = run("A or B (first per day)", lambda r, s, f: all(f[c] for c in A) or all(f[c] for c in B), key)
    print()
t = run("A or B detail (20,20)", lambda r, s, f: all(f[c] for c in A) or all(f[c] for c in B), (20, 20))
for x in t: print("  ", x[0], f"{x[1]//60}:{x[1]%60:02d}", x[2], x[3])
