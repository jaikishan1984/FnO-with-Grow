"""Probe how far back Groww serves NIFTY candles (read-only data calls)."""
import asyncio, sys
sys.path.insert(0, ".")
from app.mcp_client import MCPClient
from app.groww_oauth import GrowwOAuth
from app.groww_data import parse_candles
from app.indicators import ist_date
async def main():
    import app.main as m
    for name, seg, iv, s, e in [("Nifty 50","INDEX",5,"2026-06-01","2026-06-05"),("Nifty 50","INDEX",5,"2026-05-01","2026-05-05"),
                                ("Nifty 50","INDEX",1,"2026-06-01","2026-06-02"),("Nifty futures","FNO",5,"2026-06-01","2026-06-05"),
                                ("Nifty 50","INDEX",1440,"2026-04-01","2026-06-05")]:
        try:
            raw = await m.mcp.call_tool("fetch_historical_candle_data", {"company_name": name, "segment": seg, "interval_in_minutes": iv, "start_date": s, "end_date": e})
            c = parse_candles(raw); ds = sorted({ist_date(b["t"]) for b in c})
            print(name, seg, iv, s, e, "->", len(c), "candles", ds[:1], ds[-1:])
            if not c: print("   raw:", str(raw)[:300])
        except Exception as x:
            print(name, seg, iv, s, e, "ERR", str(x)[:200])
asyncio.run(main())
