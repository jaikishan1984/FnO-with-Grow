---
name: nifty-rules
description: Turn the user's plain-English intraday NIFTY option rules into config/rules.yaml for the Nifty Options Desk, validate them, and backtest them on loaded candles. Use when the user shares, changes or asks to test trading rules, setups, entry/exit conditions, timeframes, strike selection or SL/target.
---

# Writing intraday rules for the desk

The desk evaluates `config/rules.yaml` on every **closed** candle of `entry_timeframe`.
A setup fires only when **all** its conditions pass. Read the header of
`config/rules.yaml` for the exact grammar before editing.

## Steps

1. **Restate the rules back to the user** as a numbered list of concrete conditions, one per line,
   each with timeframe, operand, operator and value. Ask about anything ambiguous before writing:
   - "above VWAP": NIFTY index has no volume, so true VWAP isn't available. Offer EMA / ORB / prev-day levels instead,
     or futures VWAP once Groww futures candles are mapped.
   - "breakout": which level (ORB high, previous-day high, swing high) and on a close or a wick?
   - "trend": which indicator and timeframe defines it?
   - Exits: index-point SL/target, premium %, or both? Trailing?
   - Strike: ATM / ITM1 / OTM1? Time window? Max trades?
2. **Map each condition** to the grammar. Supported operands: `close open high low ema_N rsi_N atr_N
   supertrend_dir prev_day_high prev_day_low orb_high orb_low <number>`; ops: `gt lt gte lte cross_above cross_below`.
   If a rule needs something missing (VWAP, CPR, pivots, candle patterns, OI/PCR), say so plainly and add
   it to `app/rules.py` (`OPERAND` regex + `Series.get`) and `app/indicators.py`, with a quick unit check.
3. **Write `config/rules.yaml`**: keep the header comment, set a descriptive `name`, one setup per direction.
   Never touch `config/guardrails.yaml` here: risk limits are the user's to set.
4. **Validate**: `curl -s localhost:8000/api/rules` must show `"errors": []`.
   (The server reloads rules every tick; no restart needed.)
5. **Backtest**: `curl -s localhost:8000/api/backtest` and report count, win rate, net index points,
   with its limits stated: only ~5 loaded days, index points only, no premium, theta, slippage or costs.
   Too few trades means the result says nothing yet.
6. Summarise what changed. Present the result as "how these rules behaved", not as a recommendation to trade.
