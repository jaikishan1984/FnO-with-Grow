"""S05 6-month study (user, 2026-12-13): pull Groww data, 1 Jun – 11 Dec 2026 (+ May warm-up). Read-only data calls.
Saves data/research/s05/candles.json and iv_raw.json."""
import asyncio, json, sys, time
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, ".")
from app.groww_data import parse_candles
from app.indicators import ist_date

OUT = Path("data/research/s05"); OUT.mkdir(parents=True, exist_ok=True)
START, WARM, END = date(2026, 6, 1), date(2026, 5, 1), date(2026, 12, 11)


def chunks(a: date, b: date, days: int):
    while a <= b:
        e = min(b, a + timedelta(days=days - 1))
        yield a, e
        a = e + timedelta(days=1)


async def get(m, name, seg, iv, a, b, step):
    out = {}
    for s, e in chunks(a, b, step):
        for attempt in range(3):
            try:
                raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": name, "segment": seg,
                                            "interval_in_minutes": iv, "start_date": str(s), "end_date": str(e)})
                for x in parse_candles(raw):
                    out[x["t"]] = x
                break
            except Exception as ex:  # noqa: BLE001
                if "No valid exact match" in str(ex):
                    return []
                print("  retry", name, s, e, str(ex)[-90:]); await asyncio.sleep(2)
    return [out[k] for k in sorted(out)]


async def main():
    import app.main as m
    d = {}
    d["5m"] = await get(m, "Nifty 50", "INDEX", 5, WARM, END, 30)
    d["15m"] = await get(m, "Nifty 50", "INDEX", 15, WARM, END, 60)
    d["1m"] = await get(m, "Nifty 50", "INDEX", 1, START - timedelta(days=3), END, 7)
    d["fut5m"] = await get(m, "Nifty futures", "FNO", 5, date(2026, 9, 1), END, 30)
    for k, v in d.items():
        ds = sorted({ist_date(b["t"]) for b in v})
        print(k, len(v), "candles", len(ds), "days", ds[0] if ds else None, "→", ds[-1] if ds else None)
    json.dump(d, open(OUT / "candles.json", "w"))
    # December-2026 monthly options (listed since before June): every 100-pt strike NIFTY visited, 15-min, for daily IV
    lo = min(b["l"] for b in d["5m"] if ist_date(b["t"]) >= START)
    hi = max(b["h"] for b in d["5m"] if ist_date(b["t"]) >= START)
    strikes = list(range(int(lo // 100) * 100 - 100, int(hi // 100) * 100 + 300, 100))
    print("IV strikes", strikes[0], "…", strikes[-1], len(strikes))
    iv = {}
    for k in strikes:
        for sd in ("CE", "PE"):
            sym = f"NIFTY26DEC{k}{sd}"
            iv[sym] = await get(m, sym, "FNO", 15, START, END, 60)
        print(" ", k, len(iv[f"NIFTY26DEC{k}CE"]), len(iv[f"NIFTY26DEC{k}PE"]))
    json.dump(iv, open(OUT / "iv_raw.json", "w"))

asyncio.run(main())
