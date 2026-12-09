# Nifty Options Desk

A personal dashboard that watches **NIFTY** during market hours, checks a fixed set of intraday rules on every
5-minute candle, and **paper-trades** (simulated trades, no real money) NIFTY weekly options when every rule passes.
Data comes only from **Groww's official MCP server** (you log in with your own Groww account).

> ⚠️ **Read this first**
> - This is a **paper-trading and learning tool**, not investment advice. Signals only describe what the rules in
>   `config/rules.yaml` say; they are not recommendations.
> - The desk **never places real orders**. Groww's MCP server has no order tool. Any real trade is yours to place in the Groww app.
> - Options trading is risky; most intraday option buyers lose money. Paper-trade for weeks before trusting anything.

---

## What it does

- **9:15–9:30 · Watch:** indicators collect data; no signals.
- **9:30 · Day side:** shows the day's bias, 🟢 GREEN (CALL side) or 🔴 RED (PUT side), from a 10-indicator strength meter.
- **9:35–12:15 · Action:** checks the rules on every closed 5-minute candle. When all pass it shows **SIGNAL: BUY …**
  with the ITM strike, entry, target and stop, and (in auto paper mode) takes the trade itself.
- **12:15–15:00 · Keep watching:** later setups are paper-tracked as *observed* (shown dimmed, not counted).
- **15:20 · Square-off:** any open trade is closed; a day report is written to `data/reports/<date>.md`.
- **Day table:** one table of every trade the rules produced today — taken, **missed** (desk was off), and observed —
  with option points, how far NIFTY moved, money needed, Groww charges (brokerage, STT, exchange, SEBI, stamp, GST) and net P&L.
- **Hard day stops:** −₹2,500 or +₹2,500 for the day → no more counted trades (the desk keeps watching).
- **Stop trading today** button (kill switch) ↔ **Start trading again**.
- **Expiry-day banner** on NIFTY weekly expiry (Tuesday), and a **Groww data health** card listing any data glitches.

### The trading rules (summary)
- Setups: **A** trend pullback, **B** opening-range breakout, **C** strong-trend pullback (9 EMA vs 15 EMA, RSI, ORB, etc.).
- **Room rule:** NIFTY must have ≥ 100 points of room left today (based on the 10-day average range).
- **Strike:** ITM only — the nearest ITM strike whose +20 premium needs ≤ 28 NIFTY points (Black-Scholes, live IV).
- **Exit:** target **+20 option points**, stop **NIFTY −25 points**, square-off 15:20.
- **Size:** 1 lot (65 qty). All of this is editable in `config/rules.yaml` and `config/guardrails.yaml`.

---

## What you need

- 💻 **A Mac or Linux computer** (Windows works via WSL). It must stay on and awake 9:15–15:30.
- 🐍 **Python 3.11 or newer** (`python3 --version`). Tested on 3.15.
- 🔧 **git** to download the code.
- 📈 **Your own Groww account** with F&O enabled. Each person logs in with **their own** account; never share logins.
- 🌐 **A browser** (Chrome, Safari, Firefox) and an internet connection.
- 🔌 **Free ports 8000 and 52155** on your computer (8000 = dashboard, 52155 = Groww login return address).
- ❌ **Not needed:** any API key, paid data feed, or cloud server. Everything runs on your own computer (localhost).

---

## Setup (one time, ~5 minutes)

1. **Download the code**
   ```bash
   git clone https://github.com/jaikishan1984/FnO-with-Grow.git
   cd FnO-with-Grow
   ```
2. **Start the desk** (the first run creates a `.venv` and installs the 4 Python packages in `requirements.txt`)
   ```bash
   ./run.sh
   ```
   If you see *permission denied*, run `chmod +x run.sh` once.
3. **Open the dashboard:** http://localhost:8000
4. **Connect Groww:** click **Connect Groww** (top right) → log in on groww.in with your own account → you're sent back
   to the desk. The badge turns **Groww live ✓ · AUTO PAPER**.
5. **Check your settings** in `config/guardrails.yaml` (open in any text editor):
   - `capital_inr`: your capital (default 20000)
   - `default_lots`, `lot_size`: 1 lot × 65 qty (check NSE's current NIFTY lot size)
   - `max_daily_loss_inr`, `max_daily_profit_inr`: the ±₹2,500 day stops
   - `mode: paper`, `auto_trade: true`: simulated trades only. **Keep it on paper.**

> 🔒 Your Groww login is saved only on your computer in the `.secrets/` folder. It is never uploaded (`.gitignore`
> excludes it). **Never share or commit `.secrets/`.**

---

## Daily use

1. **Before 9:15:** start the desk from a Terminal:
   ```bash
   cd FnO-with-Grow && ./run.sh
   ```
   Keep the Terminal window open all day. On a Mac, stop it sleeping with `caffeinate -i ./run.sh` instead.
2. **Open http://localhost:8000** and click **Connect Groww** — Groww's login expires every morning at 6 AM, so it's one click a day.
3. **Leave it running.** The desk does everything in auto paper mode until 15:20. If you start late, it replays the day
   from 9:15 and marks earlier trades as **MISSED (desk off)**.
4. **Want to stop for the day?** Click **■ Stop trading today**. Click **▶ Start trading again** to undo.
5. **After 15:30:** read the day report in `data/reports/<date>.md`, then stop the desk with **Ctrl+C** in the Terminal.

### Reading the screen
- **Top bar:** NIFTY price, date, time, data status, Stop trading button. A red **EXPIRY DAY** banner on expiry day.
- **Guide box:** what the desk is doing now (watching, day side, SIGNAL, in a trade, day done).
- **Watch box:** after a day stop, what the next setup would be and how close the indicators are.
- **Tiles:** CALL/PUT signals, trades taken, missed, won, lost, profit, loss, net P&L.
- **Day table:** every trade today. 👁 flashing = trade running now; dimmed = observed only; highlighted = missed.
- **Groww data health:** any failed or slow Groww calls today.

---

## Change the rules or limits

- **Rules:** `config/rules.yaml` (setups, timings, targets, stops, strike choice). The desk reloads it automatically.
  Check it at http://localhost:8000/api/rules (`"errors": []` means OK) and backtest at http://localhost:8000/api/backtest.
- **Limits and mode:** `config/guardrails.yaml`. Picked up automatically within a few seconds.
- **Charges:** `config/charges.yaml` (estimates of Groww/NSE rates; check Groww's pricing page).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| http://localhost:8000 doesn't load | The desk isn't running. Run `./run.sh` again and keep that Terminal open. |
| "Groww not connected" / 401 errors | Login expired (6 AM daily). Click **Connect Groww** again. |
| Groww login page hangs | Delete `.secrets/groww_client.json`, restart the desk, click **Connect Groww**. |
| "address already in use" | Another copy is running. Close it, or run `lsof -i :8000` and stop that process. |
| No signals all day | Normal on sideways days: every rule must pass. The guide box shows which ones didn't. |
| Mac went to sleep, trades missing | Start with `caffeinate -i ./run.sh`; missed trades still appear in the table from the replay. |

---

## Project layout

| Path | What it is |
|---|---|
| `run.sh` | Starts the desk on http://localhost:8000 |
| `app/main.py` | Web server and the background loop (checks every few seconds) |
| `app/groww_oauth.py`, `app/mcp_client.py` | Groww login (OAuth) and Groww MCP client |
| `app/groww_data.py` | Groww data (candles, option chain, greeks, prices) plus a practice mock |
| `app/rules.py`, `app/indicators.py`, `app/strength.py` | Rules engine, indicators, strength meter |
| `app/chain.py`, `app/trading.py` | Option-chain rules, strike pick, signals, paper trades, journal |
| `app/catchup.py` | Replays the day from 9:15 (missed trades) |
| `app/charges.py` | Per-trade charges |
| `config/` | Rules, guardrails, charges, Groww tool mapping |
| `static/` | The dashboard (HTML/JS) |
| `research/` | Scripts used to test the rules on past Groww data |
| `data/` | Your journal, reports, replays (local only, not uploaded) |

---

*Built for personal paper trading. Use at your own risk; nothing here is financial advice.*
