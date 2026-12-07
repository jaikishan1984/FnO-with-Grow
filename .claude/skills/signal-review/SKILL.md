---
name: signal-review
description: Review the Nifty Options Desk's current or pending signal against the user's own rules and guardrails, and explain clearly why it fired (or how close each setup is). Use when the user asks "is this trade valid", "why did it signal", "what's the setup now", "should I approve", or wants a market read from the desk.
---

# Reviewing a signal

Uses the read-only `nifty-desk` MCP server (tools: `desk_state`, `candles`, `rules`, `backtest`, `journal`).
If it's not connected, fall back to `curl -s localhost:8000/api/state` etc. If the desk isn't running, say so.

## Steps

1. `desk_state`: note spot, data source (flag `dryrun` as scripted mock data),
   mode, kill switch, pending signals and their `blocked_by`, today's realised P&L vs `max_daily_loss_inr`.
2. For the signal (or each setup if none): list every condition with its live values and pass/fail.
   Say which ones decided it (e.g. "EMA9 crossed EMA21 on the 10:35 bar; 15m close 42 pts above EMA21").
3. `candles` 5m (last ~30) and 15m (last ~12): describe context objectively: distance from EMA21,
   recent range, whether the trigger bar was unusually large, proximity to prev-day high/low or ORB levels.
4. Check guardrails: trades left today, loss budget left, cooldown, time to square-off, signal expiry.
5. Output a compact card:
   ```
   Signal: BUY NIFTY <expiry> <strike> CE   (setup id, bar time)
   Rules:  4/4 passed  — <one-line why>
   Context: <2–3 factual observations>
   Guardrails: OK | BLOCKED (<reasons>)
   Risk if approved: qty, index SL/target, approx ₹ at SL (index pts × 0.5 × qty)
   ```
6. The decision is the user's. Don't call a trade "good" or tell them to take it. Report whether it
   matches **their** rules and guardrails, and flag anything unusual. Never place, approve or modify
   orders yourself; approval happens only via the user's click in the desk UI.
