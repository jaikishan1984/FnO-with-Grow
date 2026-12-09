"""Pull the full 90-day Groww 5m retention (index + near-month futures) in two chunks, plus 1-day candles for ADR."""
import asyncio, sys, json
sys.path.insert(0, ".")
import app.main as m
from app.groww_data import parse_candles
from app.indicators import ist_date
async def get(name, seg, iv, chunks):
    out = {}
    for so, eo in chunks:
        a = {"company_name": name, "segment": seg, "interval_in_minutes": iv, "start_offset": so}
        if eo: a["end_offset"] = eo
        for b in parse_candles(await m.mcp.call_tool("fetch_historical_candle_data", a)):
            out[b["t"]] = b
    return [out[k] for k in sorted(out)]
async def main():
    ch = (("90D", "45D"), ("46D", None))
    d = {"5m": await get("Nifty 50", "INDEX", 5, ch), "fut5m": await get("Nifty futures", "FNO", 5, ch),
         "15m": await get("Nifty 50", "INDEX", 15, ch)}
    for k, v in d.items():
        ds = sorted({ist_date(b["t"]) for b in v}); print(k, len(v), "candles", len(ds), "days", ds[0], "→", ds[-1])
    json.dump(d, open("data/research/candles_90d.json", "w"))
asyncio.run(main())
