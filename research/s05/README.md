# S05 combinations, 1 Jun – 11 Dec 2026 (user, 2026-12-13)

Workbook: `docs/NIFTY_S05_combinations_Jun-Dec.xlsx` (same layout as `docs/NIFTY_rule_combinations_6m.xlsx`, own data).
Every combination of the desk's current rules (rule set S05): 6 setup families × 5 filters (each on/off) × all / first trade
a day × 48 exit settings (stop 15/20/25/30 × fixed target 20/25/30/40 × fixed / chart / chart+trail10) = 193,536 combinations
on 135 Groww trading days.

Run from the project root with Groww connected (all calls read-only):

1. `.venv/bin/python research/s05/pull.py`: Groww 5m/15m/1m NIFTY index (May warm-up → 11 Dec), NIFTY futures (from 30 Sep),
   December-2026 monthly options 15m (for each day's implied vol) → `data/research/s05/`
2. `.venv/bin/python research/s05/gen.py`: every setup hit with the desk's own Engine + filter flags (room taken out of the
   setups and kept as the RM flag) → `cands.pkl`
3. `.venv/bin/python research/s05/outcomes.py`: the option trade per signal and exit setting (S05 delta-0.55 strike, Black-Scholes
   with the day's IV, app/exits.py for targets / trailing, charges) → `outcomes.pkl`
4. `.venv/bin/python research/s05/combos.py`: all combinations (8 processes, ~15 s) → `combos.pkl`
5. `.venv/bin/python research/s05/prep.py`: picks, shortlist, trades, rule impact → `book.pkl`
6. `<python with openpyxl> research/s05/xlsx.py data/research/s05/book.pkl docs/NIFTY_S05_combinations_Jun-Dec.xlsx`

Checks: `verify.py` (fast replay = plain replay, 26 random combinations), `verify_engine.py` (unmodified rules.yaml fires on
the same 1,472 setup candles as the study's RM hits), `check_bs.py` (estimated vs real weekly premiums, 2–11 Dec: level
±14 %, 30/60-min moves within 5/7 pts, same direction 100 %, estimates ≈ 10 % smaller).

Result (1 lot, after charges):
- Desk today (all 6 setups, RM, SL25 T25 chart): 327 trades, 51 % targets, ₹50,439, worst drawdown −₹27,744, June −₹20,442.
- RECOMMENDED, chosen on Jun–Sep only: P3+SRR+SRB+B+SC | RM,DB,AM | all | SL30 T20 fixed: 192 trades, 70 % targets,
  ₹54,206, drawdown −₹6,304, profit in all 7 months; Oct–Dec (unseen when picked) +₹21,083. All 17 Jun–Sep qualifiers made
  money in Oct–Dec.
- Not applied to config/rules.yaml: the desk still runs S05 as set on 13 Dec.
