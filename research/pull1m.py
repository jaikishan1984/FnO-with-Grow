"""Pull 1-minute NIFTY spot candles from Groww for the research window, in 10-day chunks (5000-row limit)."""
import asyncio, sys, json
sys.path.insert(0, ".")
import app.main as m
from app.groww_data import parse_candles
from app.indicators import ist_date
async def main():
    out = {}
    for s in range(90, 0, -9):
        a = {"company_name": "Nifty 50", "segment": "INDEX", "interval_in_minutes": 1, "start_offset": f"{s}D"}
        if s - 10 > 0: a["end_offset"] = f"{s - 10}D"
        try:
            for b in parse_candles(await m.mcp.call_tool("fetch_historical_candle_data", a)): out[b["t"]] = b
        except Exception as e: print(s, "ERR", str(e)[:120])
    v = [out[k] for k in sorted(out)]; ds = sorted({ist_date(b["t"]) for b in v})
    print("1m", len(v), "candles", len(ds), "days", ds[0], "→", ds[-1])
    json.dump(v, open("data/research/candles_1m.json", "w"))
asyncio.run(main())
