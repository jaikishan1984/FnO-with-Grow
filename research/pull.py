import asyncio, sys, json
sys.path.insert(0, ".")
import app.main as m
from app.groww_data import parse_candles
from app.indicators import ist_date
async def main():
    p = m.live
    out = {}
    for key, args in {"5m": {"company_name": "Nifty 50", "segment": "INDEX", "interval_in_minutes": 5},
                      "15m": {"company_name": "Nifty 50", "segment": "INDEX", "interval_in_minutes": 15},
                      "fut5m": {"company_name": "Nifty futures", "segment": "FNO", "interval_in_minutes": 5}}.items():
        raw = await p.call_tool("fetch_historical_candle_data", {**args, "last_n_days": 89})
        c = parse_candles(raw)
        out[key] = c
        days = sorted({ist_date(b["t"]) for b in c})
        print(key, len(c), "candles", len(days), "days", days[0], "→", days[-1], "vol sample", c[len(c)//2].get("v"))
    json.dump(out, open("data/research/candles_89d.json", "w"))
asyncio.run(main())
