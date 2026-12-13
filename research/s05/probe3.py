import asyncio, sys
sys.path.insert(0, ".")
from app.groww_data import parse_candles
async def main():
    import app.main as m
    for sym in sys.argv[1:]:
        for day in ("2026-06-02","2026-08-03","2026-10-01"):
            try:
                raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": sym, "segment": "FNO", "interval_in_minutes": 5, "start_date": day, "end_date": day})
                c = parse_candles(raw); print(sym, day, len(c), c[:1] and (c[0]['c'] if 'c' in c[0] else c[0]))
            except Exception as x: print(sym, day, "ERR", str(x)[-80:])
asyncio.run(main())
