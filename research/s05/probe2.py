import asyncio, sys
sys.path.insert(0, ".")
from datetime import date
from app.groww_data import parse_candles
from app import instrument as inst
async def main():
    import app.main as m
    tests = [(date(2026,6,2),"2026-06-01",24000),(date(2026,6,30),"2026-06-15",24000),(date(2026,9,1),"2026-08-28",24500),
             (date(2026,10,27),"2026-10-20",25500),(date(2026,12,8),"2026-12-03",26000),(date(2026,12,29),"2026-12-03",26000)]
    for exp, day, k in tests:
        for side in ("CE",):
            sym = inst.contract_symbol(exp, k, side)
            try:
                raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": sym, "segment": "FNO", "interval_in_minutes": 5, "start_date": day, "end_date": day})
                c = parse_candles(raw); print(sym, day, len(c), str(raw)[:160] if not c else c[0])
            except Exception as x: print(sym, day, "ERR", str(x)[:200])
asyncio.run(main())
