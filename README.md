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


## Set up on Windows (step by step)

**1. Install Python** (one time)
- Download Python 3.12 or newer from https://www.python.org/downloads/windows/
- Run the installer. On the first screen **tick "Add python.exe to PATH"**, then click **Install Now**.

**2. Install Git** (one time)
- Download from https://git-scm.com/download/win and install with the default options.

**3. Download the desk and start it** (one time)
- Press the Windows key, type `cmd`, press Enter.
- Paste this line and press Enter:
  ```
  git clone https://github.com/jaikishan1984/FnO-with-Grow.git && cd FnO-with-Grow && run.bat
  ```
- The first start installs what the desk needs (about a minute). Then the browser opens **http://localhost:8000**.
- If Windows Firewall asks, click **Cancel** (the desk only runs on your own PC, nothing needs to come in).

**4. Connect your Groww account**
- On the desk, click **Connect Groww** and log in on groww.in with **your own** account.
- Your Groww login and all your data stay on your PC (folders `.secrets` and `data` inside `FnO-with-Grow`).

**5. Live trading (real orders, optional)**
- Needs your own **Groww Trade API** subscription (groww.in → Trading APIs).
- On the desk click the orange **⚡ Set up LIVE trading** button (top, next to Connect Groww), paste your TOTP token,
  TOTP secret and the IP you registered on Groww, click **Test connection**, then **Switch LIVE ON** when you're ready.

**6. Or use Dhan instead of Groww (optional)**
- At the top of the desk pick **Broker → Dhan** (or on the ⚡ Live page). Market data and, with Live ON, real orders then
  come from Dhan. Switch back to Groww the same way. The broker can't be changed while Live is ON or a live trade is open.
- Needs Dhan's **Data API plan (₹499/month)** for prices, candles and the option chain; Dhan's Trading APIs are free.
- On the ⚡ Live page: paste your **Dhan Client ID** and an **access token** (web.dhan.co → Profile → Trading & Data APIs →
  Generate Access Token; valid 24 h, the desk renews it while it's valid). Optional: your Dhan **PIN + TOTP secret**
  (Dhan Web → Setup TOTP) so the desk makes a new token by itself every day. All stay in `.secrets/dhan.json` on your PC.
- Then **Test connection**, register your **static IP** on Dhan (web.dhan.co → Static IP; locked for 7 days once set) and
  tick it on the Live page. Exchanges require a registered static IP per client for API orders (for Groww too), and NSE's
  circular of 20 Nov 2026 limits static-IP API access to self-coding retail clients: check with Dhan that your account qualifies.
- Live on Dhan: one **Super Order** per trade (market BUY + target + stop held by Dhan, INTRADAY). Details: `docs/DHAN.md`.
  Never tried against the real Dhan API yet: watch your first live day closely.

**Every day after that**
- Open the `FnO-with-Grow` folder (it's in `C:\Users\<your name>\`) and **double-click `run.bat`**.
- Keep the black window open while you use the desk. Close it to stop the desk.
- Keep the PC awake during market hours (Settings → System → Power → Sleep: Never, while plugged in).

**Get the latest version**
- In `cmd`: `cd FnO-with-Grow` then `git pull`, then double-click `run.bat`.

**Optional: a password for your desk**
- In `cmd` inside the folder: `.venv\Scripts\python -m app.users add --admin` (it asks for a username and password).

**If something goes wrong**
- `'git' is not recognized` or `'python' is not recognized` → reinstall that program (for Python, tick "Add to PATH") and open a new `cmd` window.
- `address already in use` → the desk is already running in another black window: use that one, or close it and start again.
- Packages failed to install → delete the `.venv` folder inside `FnO-with-Grow` and double-click `run.bat` again.

## Instruments: NIFTY, BANK NIFTY, SENSEX, NATURAL GAS

The desk watches four instruments at once, each on its own desk with the **same rules**. The tabs at the top of every
page show all four (price, day change, open trade, today's trades and ₹ P&L, LIVE); click one to see its full desk.

- Point values in the rules (+20 / −20 option pts, room 100, strong candle 30, ≤ 200 ITM …) are written for NIFTY and
  scaled to each instrument's normal daily range: BANK NIFTY ×2.85, SENSEX ×3.25, NATURAL GAS ×0.025
  (`config/instruments.yaml`). The rules were tested on NIFTY only.
- NATURAL GAS (MCX): Groww gives no OI/PCR data for it, so the PCR / OI-wall rules are skipped there. It is watched in the
  same 9:15–15:30 hours as the others.
- Each instrument has its own Stop trading button, journal, history and **Live switch**. Live starts OFF for the new
  ones; turn it on per tab on its Live page (the Groww key is shared). Several desks with Live ON can each hold a trade
  at the same time, so keep enough funds in Groww.
- One Groww login covers all four. The practice run (dry run) is on the NIFTY tab.

## What it does

- **9:15–9:30 · Opening:** first tile shows the 9:15–9:30 result (🟢 GREEN / 🔴 RED / ⚪ NEUTRAL) from a 10-indicator meter.
- **9:30–10:30 · First hour:** second tile, verdict at 10:30: 📈 TRENDY GREEN / 📉 TRENDY RED / 🌀 CHOPPY.
  A **choppy day** (NIFTY kept < 35% of its 9:15–10:30 swing) means no new counted trades after 10:30.
- **Every hour to 15:30:** one small tile per hour (10:30–11:30 … 14:30–15:30), each with a one-line reason
  and that hour's trades, or why there was no signal.
- **Day summary (final at 15:30):** how the whole day was (TRENDY GREEN / RED, NEUTRAL or CHOPPY, same rule on 9:15–15:30),
  the day hour by hour, all trades (counted, watched, missed) and 2–3 pointers on what went right or wrong.
  Also written at the top of the day report.
- **Premium pulse (9:15–15:30, every 2 s):** the 3 nearest ITM CALLs and PUTs vs NIFTY, judged separately over
  1, 5 and 15 minutes. ALL GREEN / ALL RED only when all three agree. Information only (not backtested yet).
- **9:35–14:00 · Action:** checks the rules on every closed 5-minute candle. When all pass, the desk shows the trade
  (strike, entry, target, stop) and, in auto paper mode, takes it. Each trade is labelled **💪 STRONG / NORMAL / ⚠️ WEAK**
  from how trending the last hour and the whole day were.
- **After 14:00 · Keep watching (until 15:15):** later setups are paper-tracked as *watch only* (dimmed, not counted).
- **15:20 · Square-off:** any open trade is closed; a day report is written to `data/reports/<date>.md`.
- **Day table:** every trade today — taken, **missed** (desk was off) and watch-only — with option points, NIFTY move,
  money needed, Groww charges and net P&L.
- **Hard day stops:** −₹2,500 or +₹2,500 for the day → no more counted trades (the desk keeps watching).
- **Stop trading today** button (kill switch) ↔ **Start trading again**. **Expiry-day banner** on Tuesdays.

### The trading rules (summary)
Tested on 60 days of Groww data (`research/README.md`): about **85% of trades reached +20 option points before −20**
(29 of 34; earlier rule sets 69–77%). Past results don't guarantee future ones.
- **Setups:** **P1** strong dip in a trend (RSI, MACD, candle body ≥ 30 pts) and **P3** calm pullback (Supertrend, 9 EMA).
- **Room rule:** NIFTY needs room for the move (today's range vs the 10-day average).
- **Choppy day:** judged at 10:30 (see above).
- **Price action:** the entry candle must close strong (top 70% of its range, bottom for a PUT) and its last
  3 one-minute candles must move with the trade; otherwise the setup is watch only.
- **Option chain:** PCR, Call vs Put OI, OI walls; PCR 1.10–1.20 = scalp ±10 option points.
- **Strike:** ATM or ITM (never OTM), up to 200 points deep, premium ≤ ₹250, the one that reaches +20 fastest.
  ITM only when IV < 15 or on expiry day; Greeks (higher delta, lower theta, lower OI) break ties.
- **Exit:** target **+20 option points**, stop **−20 option points** (1:1), square-off 15:20.
- **Size:** 1 lot (65 qty), capital ₹25,000. Editable in `config/rules.yaml` and `config/guardrails.yaml`.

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
The page reads top to bottom: **Today so far → Hour by hour → Premium pulse → Trades → Charts.**
- **Top bar:** NIFTY price, date, time, data status, Stop trading button. A red **EXPIRY DAY** banner on expiry day.
- **Premium pulse (big glowing box):** 1 / 5 / 15-minute verdicts for the ITM CALL and PUT premiums, and the overall verdict.
- **Verdict tiles:** 9:15–9:30, 9:15–10:30, then one per hour to 15:30, and the day summary card under them. Rule: how much of its swing NIFTY kept —
  TRENDY ≥ 35%, NEUTRAL 20–35%, CHOPPY < 20%.
- **Main box:** what the desk is doing now (watching, signal, in a trade with its STRONG/NORMAL/WEAK label, day done).
- **Stat boxes:** CALL/PUT signals, trades taken, missed, won, lost, profit, loss, net P&L.
- **Trade journal** (link on the main page, http://localhost:8000/trades): every trade today from 9:15, oldest first,
  with entry and exit, premium, NIFTY move, a small NIFTY chart around the trade, and a 3-line review: why it was taken or only watched, what the market
  and the pulse said, and what happened (a normal loss inside the rules, or which warning signs were there). 👁 = running now.
- **Day rules (2026-12-10):** every setup that passes the rules is a counted paper trade (no watch-only, no daily ₹
  stop, no trade-count limit), one trade open at a time, last entry 14:30, every open trade closed at 15:00. No "missed" trades: only what the desk took while running. Setups after 14:30
  (14:31–15:20) are watched for history, not counted, and closed by 15:29. After entry:
  target +20 → +30 when the 1/5/15-min premium pulse and the hour's trend all back the trade (stop stays −20); a trade
  that isn't working after 15 minutes (never above +10, pulse and trend not with it) is cut.
- **History** (link under the trade journal, http://localhost:8000/history): the main screen starts blank every morning.
  At midnight the finished day is saved to `data/archive/<date>.json` and listed here by month → week (Mon–Fri, Week 1, 2…
  of the month) → day, with the day verdict, counted trades and P&L. Tap a day to open its full trade journal
  (`/trades?date=YYYY-MM-DD`). Everything older than 31 days (archive, reports, pulse, replay files, journal lines) is
  deleted automatically.
- **Charts:** NIFTY 5-minute and 15-minute. (Data health, how-to and indicator details are hidden for now.)

---

## Change the rules or limits

- **Rules:** `config/rules.yaml` (setups, timings, targets, stops, strike choice). The desk reloads it automatically.
  Check it at http://localhost:8000/api/rules (`"errors": []` means OK) and backtest at http://localhost:8000/api/backtest.
- **Limits and mode:** `config/guardrails.yaml`. Picked up automatically within a few seconds.
- **Charges:** `config/charges.yaml` (estimates of Groww/NSE rates; check Groww's pricing page).

---

## Run it in the cloud (free)
To use the desk from your phone or any computer without keeping the Mac on, follow
[deploy/ORACLE.md](deploy/ORACLE.md) (Oracle Cloud Always Free, Mumbai; recommended) or [deploy/README.md](deploy/README.md) (a free Google Cloud VM), one setup command, a desk password, and a
copy-paste Groww login each day.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| http://localhost:8000 doesn't load | The desk isn't running. Run `./run.sh` again and keep that Terminal open. |
| "Dhan not connected" | Dhan's access token expired (24 h): paste a new one on the ⚡ Live page, or save PIN + TOTP there. Data calls also need Dhan's Data API plan. |
| "Groww not connected" / 401 errors | Login expired (6 AM daily). Click **Connect Groww** again. |
| Groww login page hangs | Delete `.secrets/groww_client.json`, restart the desk, click **Connect Groww**. |
| "address already in use" | Another copy is running. Close it, or run `lsof -i :8000` and stop that process. |
| No signals all day | Normal on sideways days: every rule must pass. The guide box shows which ones didn't. |
| Mac went to sleep | Nothing is lost. On wake the desk catches up from Groww's history: trades the rules took while it slept are added as normal (counted) paper trades, and an open trade is closed at its target or stop if that was hit while asleep. Works while the Groww login is valid (until 6 AM). To keep it running live, start with `caffeinate -is ./run.sh` on the charger. |

---

## Project layout

| Path | What it is |
|---|---|
| `run.sh` | Starts the desk on http://localhost:8000 |
| `app/main.py` | Web server and the background loop (checks every few seconds) |
| `app/groww_oauth.py`, `app/mcp_client.py` | Groww login (OAuth) and Groww MCP client |
| `app/groww_data.py` | Groww data (candles, option chain, greeks, prices) plus a practice mock |
| `app/broker.py`, `app/dhan.py` | Broker drop-down (Groww / Dhan); Dhan data + Super Order trading (`docs/DHAN.md`) |
| `app/live.py` | Live orders (mirrors counted paper trades on Groww or Dhan) |
| `tests/fake_dhan.py`, `tests/test_dhan.py` | Fake Dhan server and the Dhan tests (`.venv/bin/python -m tests.test_dhan`) |
| `app/rules.py`, `app/indicators.py`, `app/strength.py` | Rules engine (incl. choppy day, price action), indicators, strength meter |
| `app/context.py` | STRONG / NORMAL / WEAK trade label |
| `app/pulse.py` | Premium pulse (ITM CALL/PUT premiums, every 2 s; samples saved in `data/pulse/`) |
| `app/chain.py`, `app/trading.py` | Option-chain rules, strike pick, signals, paper trades, journal |
| `app/catchup.py` | Replays the day from 9:15 (missed trades) |
| `app/charges.py` | Per-trade charges |
| `config/` | Rules, guardrails, charges, Groww tool mapping |
| `static/` | The dashboard (HTML/JS) |
| `research/` | Scripts used to test the rules on past Groww data |
| `data/` | Your journal, reports, replays (local only, not uploaded) |

---

*Built for personal paper trading. Use at your own risk; nothing here is financial advice.*
