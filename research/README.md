# Rule research (2026-12-08)

How `config/rules.yaml` setups A (trend pullback) and B (opening-range breakout) were chosen.
Run from the project root with Groww connected:

1. `.venv/bin/python research/pull.py`: downloads ~3 months of Groww 5m/15m index + NIFTY futures candles to `data/research/`
2. `.venv/bin/python research/feat.py`: per-candle indicators and outcomes (+20 / +25 before −15…−40 NIFTY pts)
3. `.venv/bin/python research/search.py`: tries combinations, tunes on the first 28 days, checks the rest
4. `.venv/bin/python research/final.py`: compares the chosen setups with the sheet rules and the strength meter

Result on 41 days (7 Oct – 8 Dec 2026), first signal per day, 09:20–12:15, target +20 / stop −25:
A or B 19/22 (86%), sheet rules 15/24 (62%), strength meter ≥9/12 19/41 (46%).
Index points only; the option-chain rules can't be replayed (Groww keeps no OI history). Re-run monthly.

Update 2026-12-08 (user): MACD and futures volume made `optional: true` (shown, never block). Same 41 days:
31 trades, 25 hit +20 before −25 (81%), net +350 NIFTY pts (was 22 trades, 86%, +305 with MACD required).
