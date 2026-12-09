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

## 2026-12-09: 60-day search for an 80%+ rule (user goal: 8 of 10 trades win, +20 option pts)
Data: Groww 5m index, 10 Sep – 9 Dec 2026 (60 days; Groww keeps only 90 calendar days of 5m), futures from 30 Sep.
Entries 09:20–15:00 on 5m closes, one trade at a time, max 3/day, room ≥ 100 always on. Scripts: `pull90.py`,
`feat90.py` (≈30 indicators per candle, oriented per side), `search90.py` (train 40 / test 20: overfits, 90% → 40%),
`robust90.py` (must hold in each of 3 blocks of 20 days), `compare90.py`.
- Random entry: 46% reach NIFTY +28 before −25.
- Current desk rules on these 60 days: +28 before −25 69% (40/58), +20 before −25 76%.
- Best rules that hold in every 20-day block: +28 before −25 ≈ 70–77%; +20 before −25 ≈ 78–83%.
  P1 trend dip (RSI ≥ 63 / ≤ 37 but falling, MACD not stretched, counter candle): 77% / 83%, 35 trades.
  P2 morning volume push (9:30–11:00, futures volume ≥ 1.5×): 71% / 81%, 63 trades (needs a side filter).
  P3 pullback + Supertrend + small candle: 73% / 78%, 67 trades, best net points.
  P4 strong trend near EMA 9: 69% / 81%, 48 trades.
- Conclusion: 80%+ is robust only when the win is NIFTY +20 (not +28) before −25.

### Strike ≤ 200 pts ITM (user, 2026-12-09) — `itm200.py`
+20 option pts at 200 ITM (Black-Scholes, IV 14%) needs NIFTY ≈ +29 Wed/Thu, +28 Fri, +24 Mon, +20 Tue (expiry).
With that day-specific target vs NIFTY −25: current rules 66% (37/56); P1 74% (26/35); P3 72% (49/68);
P1 or P3 71% (62/87) — Mon+Tue 27/33 = 82%, Wed–Fri 35/54 = 65%. 80%+ only holds on Monday/expiry Tuesday.

### v6 (2026-12-09, user): exits ±20 OPTION pts (1:1), ATM/ITM ≤ 200 deep fastest to +20, premium ≤ ₹250 — `v6.py`
With the ₹250 cap the fastest strike is ≈ 200 ITM Mon/Tue, 150 Fri, 100 Wed/Thu (NIFTY +24/+20/+30/+33 for +20).
P1 with a STRONG with-trend candle (body ≥ 30 pts) or P3: 44/64 = 69% (61/71/72% by block), 36 of 60 days.
Old counter-candle P1 or P3 with 1:1 exits: 64%. P1-strong alone fires once in 60 days.

### User's 5-year experience, tested 2026-12-09 — `experience.py`
- CHOPPY DAY at 10:30 (net move 9:15→10:30 < 35% of that hour's range → no new trades after 10:30):
  P1|P3 69% (44/64) → 77% (34/44), losses 19 → 9; thresholds 0.30–0.50 all 74–77%; judging at 10:15 = 69%. ADOPTED.
- 15-minute confirmation (Supertrend, EMA 9/21, RSI, candle colour, close vs EMA 9): 64–70%, fewer trades → info only.
- PCR / OI / walls / IV / Greeks / scalp: Groww keeps no OI or IV history, so not testable; applied live as the user's rules.

### Time exit (user, 2026-12-09) — `timeexit.py`, current rules, 60 days, option pts from NIFTY move (no theta)
- Now (target/stop/15:15): 34/44 = 77% target, 9 stops, net +500 option pts.
- Exit after 3/4/5/6 candles: 40–54% target, net +294 to +429. Winners often need time: 14 of 34 took > 20 min (7 took > 50 min).
- Same + hold while the entry candle's body isn't covered: 62–67% target, net +386 to +460.
- Exit only if premium still flat (±3/±5) after 4–6 candles, with or without body hold: 52–71% target, net +314 to +488.
- Stops barely drop (9 → 7–8): 5 of 9 stops hit within 20 min, before any time exit. NOT ADOPTED (every variant earns less).

### Price action on 1-minute candles (user, 2026-12-09) — `pull1m.py`, `pa1m.py`
- Groww keeps 1-min NIFTY spot candles for the whole 60-day window (61 days pulled).
- ADOPTED: entry 5-min candle closes in the top 70% of its range (bottom for PUT) AND the last 3 one-min candles moved with
  the trade: 77% (34/44) → 88% (29/33), losses 9 → 3, net +500 → +520; every 20-day block holds (7/10, 8/8, 14/15).
  Skipped trades won 45%. Engine replay with the rule: 29/34 = 85%, 4 lost.
- Not useful alone: 1-min colour counts, 1-min efficiency over 15/30 min, higher-highs counts.
- ITM premium pulse (CE/PE premiums vs spot): no premium history at this resolution → display only, logged to data/pulse/.
