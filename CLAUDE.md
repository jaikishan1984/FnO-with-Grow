# Nifty Options Desk

Localhost FastAPI app for intraday NIFTY option signals, with Groww's official MCP server
(`https://mcp.groww.in/mcp/`, OAuth) as broker and data source.

## Run
`./run.sh` (Mac/Linux) or `run.bat` (Windows, Python 3.10+) starts it on http://localhost:8000; both set PYTHONUTF8=1. Python 3.15 venv in `.venv`; the official `mcp` SDK doesn't build on 3.15,
so the MCP client (`app/mcp_client.py`) and local server (`local_mcp/desk_server.py`) are hand-written JSON-RPC.

## Layout
- `app/groww_oauth.py`: OAuth 2.1 PKCE + dynamic client registration; tokens in `.secrets/` (never commit, never print)
- `app/mcp_client.py`: Streamable-HTTP MCP client (initialize / tools/list / tools/call)
- `app/groww_data.py`: GROWW-ONLY data. One `GrowwFeed` over two backends answering the same MCP tools:
  live Groww MCP, or `GrowwMock` (dry run: scripted session returning Groww's real payload shapes on a fast clock).
  Tools: fetch_historical_candle_data (segment INDEX!), get_open_interest_analysis, get_greeks_for_fno_contract
  (query by exact contract id; text queries can return the wrong CE/PE), get_ltp. Groww MCP has NO order tool.
- Groww OAuth: registration returns Groww's shared client "GrowwAPI-MCP-Claude-Prod" with fixed redirect URIs;
  the desk uses http://localhost:52155/oauth/callback and forwards it to /auth/callback.
  No third-party data (user's explicit requirement): never add Yahoo/NSE/other feeds.
- `app/indicators.py`, `app/rules.py`: indicators, price-rule engine (R1–R3, R13–R18), R10 exits, backtester
- `app/chain.py`: option-chain rules R4 PCR, R5 OI side, R6 S/R walls, R7 IV band, R8 strike pick, R9/R20 levels
- `app/trading.py`: signals (strike, entry/target/SL premium, ₹), guardrails, paper positions, journal
- `app/catchup.py`: replays today from 9:15 (Groww index candles + each option contract's own 5m candles, segment FNO,
  exact contract id) as if the desk ran all day; trades before `data/live_since.json` are flagged MISSED. Groww has no
  OI/PCR/IV history, so chain rules use the latest snapshot (stated in the UI).
- `app/charges.py` + `config/charges.yaml`: per-trade charge split (brokerage, STT, NSE, SEBI, IPFT, stamp, GST), estimates
- `app/instrument.py` + `config/instruments.yaml`: which instrument a desk trades (NIFTY, BANKNIFTY, SENSEX, NATURALGAS)
- `app/main.py`: API + background loop (1s dry run, 10s market open, 30s otherwise); /api/dryrun/*
- `static/`: dashboard (TradingView Lightweight Charts v4 from unpkg)
- `config/rules.yaml` (rules, editable via the nifty-rules skill), `config/guardrails.yaml` (user-owned),
  `config/groww_tools.yaml` (Groww tool mapping, filled after the user authorizes)

## Safety rules for Claude in this repo
- Claude never places, approves, modifies or cancels orders, and never calls Groww order tools or the Trade API.
  Real orders only come from the user's own desk after the user switched Live ON on its /live page.
- Don't edit `config/guardrails.yaml` (mode, limits, kill switch) unless the user asks for that exact change.
- Don't type Groww credentials/OTP/PIN. The user logs in on groww.in.
- LIVE trading (user decision 2026-12-11: Groww Trade API, TOTP, FULLY AUTOMATIC, no ₹ day cap, every user on their own
  desk): `app/live.py` mirrors each COUNTED paper trade into real orders: BUY MARKET NRML (lot size from Groww's
  instrument CSV) → paper adopts the fill → OCO at Groww (target/stop, SL_M) → OCO target modified when the in-trade rule
  raises it → desk exits cancel the OCO and SELL only what `held()` says is still held (never short). Only trades opened
  < 90 s ago after Live was switched ON; watched/replay trades never. Stop trading, Live OFF, or a public-IP change
  (watchdog vs the registered IP, api.ipify.org) block NEW live entries; exits always go out. Alerts: red banner +
  LIVE chip on the desk, Mac notification. Per-desk page /live: user pastes TOTP token + TOTP secret
  (.secrets/groww_trade.json, 600) + registered IP, Test connection (no order), Switch LIVE ON/OFF (data/live.json).
  Claude never switches Live on, never enters the keys, and never runs live.py against the real Groww API; tests use a
  fake server (GROWW_TRADE_BASE / GROWW_INSTRUMENTS_URL / DESK_IP_URL env). Untested against real Groww until the user's
  first live day: product NRML (OCO needs it for F&O) means a position the desk fails to close stays open overnight.
- Describe signals relative to the user's rules. No personalised investment advice.

## Skills
`groww-connect` (setup/auth/tool mapping), `nifty-rules` (rules → yaml + backtest), `signal-review` (explain a signal).
Agent: `nifty-signal-analyst` (read-only).

Rules (2026-12-08): setups A trend pullback + B opening-range breakout, chosen by `research/` on 41 days of Groww data
(86% hit +20 before −25, index points); sheet rules kept but disabled; strength meter display only; window 09:20–12:15;
exits fixed +20/−25 NIFTY pts. MACD and volume are optional conditions (shown, never block; 81% on 31 trades). Guardrails are advisory in paper mode (user: rules first, guardrails secondary).
Rules source: Google Sheet "Nifty Options Buying Trade rules- raw" (R1–R20). 9/15 EMA: 9 above 15 (CALL) / below
(PUT) counts even if the cross happened earlier (user, 2026-12-08). A 12-indicator strength meter (`app/strength.py`,
`strength:` in rules.yaml; VWAP/volume from NIFTY futures candles) is shown live and is a second entry path. Relaxations happen only when the user asks.
Golden rules (user, 2026-12-08, later): target = +20 OPTION points (not index); stop NIFTY −25. Every setup needs
`room_up`/`room_down` ≥ 100 (today's low/high + 10-day average range vs price: "can NIFTY still run 40–50?"; 81% of
first signals reached NIFTY +28 before −25 on 41 days). Strike: ITM only (`chain.strike_pick: move`): nearest ITM strike
whose +20 needs ≤ 28 NIFTY pts (Black-Scholes, live IV). Day stops ±₹2,500 are HARD even in advisory mode. Trades show
option pts + NIFTY move. Paper trades/signals are restored from `data/journal.jsonl` on restart.
After the ±₹2,500 day stop the desk keeps paper-tracking signals as `observed` (shown dimmed, NOT counted in the day's P&L).
Rules v5 (2026-12-09, user: "8 of 10 must win, +20 option pts, strike ≤ 200 ITM, trade EVERY day, no watch-only days"):
60-day Groww research (`research/README.md`) → setups P1 trend dip + P3 calm pullback, all days, entries 09:35–14:00
(setup `until`): 60/85 = 71% (Mon/Tue 82%, Wed–Fri 65%). P2 dropped (~50% once one side is chosen). A/B/C kept, off.
The engine still supports per-setup `days` (watch-only on other days) but the user rejected using it.
New operands rsi_chg, macd_atr, range_atr. At 200 ITM +20 option pts needs NIFTY ≈ +29 Wed/Thu, +28 Fri, +24 Mon, +20 Tue.
v6 (2026-12-09, user): exits in OPTION points 1:1: target +20, stop −20 (`exits.sl_on: premium`, `premium_sl_points`;
open trades from before adopt it). Strike `chain.strike_pick: fastest`: ATM or ITM (never OTM), ≤ `max_itm_points` 200
deep, premium ≤ ₹250, smallest NIFTY move for +20. P1 candle must be STRONG with the trade (`body` ≥ 30 pts CE / ≤ −30 PE).
Test: P1 or P3 44/64 = 69%. Capital ₹25,000 (user). Dashboard: 9:15–9:30 result in its own box (`opening`), the box below
is the live trend only.
User experience (2026-12-09): CHOPPY DAY at 10:30 (`choppy_day`: 9:15 open→10:30 close < 35% of the first hour's range → no
counted trades after 10:30, watched only; test 69% → 77%). PCR 1.10–1.20 = scalp ±10 option pts (`chain.pcr.scalp_points`).
Strike (fastest mode): IV < 15 or expiry day → ITM only, else ATM allowed; Greeks tie-break (delta↑ theta↓ OI↓) among
strikes within 1 NIFTY pt of the fastest. 15-min chart shown as info only (didn't help as a filter).
Dashboard verdicts (user, 2026-12-09): box 1 = 9:15–9:30 opening result (day bias); box 2 = first hour 9:15–10:30:
TRENDY GREEN / TRENDY RED / CHOPPY from the tested 5-min choppy rule, with 15-min candles + Supertrend as confirmation
(`first_hour` in /api/state). Both are fixed once decided; the live box below shows the current trend and trades.
Trade quality (user, 2026-12-09): every signal/trade gets STRONG / NORMAL / WEAK (`app/context.py`, display only, never
blocks): trending = net move ≥ 25% of the window's range; STRONG = last 1h AND day-so-far trending (tested 85%), NORMAL =
one (69%), WEAK = neither (50%). 2h/3h shown as context; direction with/against the trade didn't help (setups buy dips).
Price action (user, 2026-12-09): `price_action` in rules.yaml: entry 5m candle closes in top 70% of its range (bottom for PE)
AND its last 3 one-minute candles (`candles_1m`, Groww interval 1) moved with the trade, else watch only (60 days: 77% → 85–88%,
losses 9 → 3–4). Premium pulse (`app/pulse.py`): 3 ITM CE + 3 ITM PE premiums vs spot every 10 s, 1/5/15-min verdict,
display only, samples saved to data/pulse/<date>.jsonl for later testing.
Top tiles (user, 2026-12-09: short page, small rounded tiles, 2 per row): 9:15–9:30, 9:15–10:30, then one tile per hour
10:30–11:30 … 13:30–14:30 (`hours` in /api/state: TRENDY GREEN/RED ≥ 35% net/range, NEUTRAL 20–35%, CHOPPY < 20%, 15-min
confirmation, trades taken in that hour), plus the premium pulse. No hourly tiles after 14:30.
Premium pulse box (user, 2026-12-09): its own highlighted full-width box above the tiles (green/red/orange glow by side),
sampled every 2 s by `price_loop` (separate from the slow candle/chain loop), 9:15–15:30. Three separate cells: 1 / 5 / 15 min,
each CALL side / PUT side / Stuck / Mixed (`pulse.WIN` thresholds; a change must hold 10/20/40 s, no flicker). Overall:
ALL GREEN or ALL RED only if all three agree, NEUTRAL if none has a side, else MIXED. Per-strike 1m/5m changes.
Sleep gaps (user, 2026-12-09: desk is ON while Groww is logged in, Mac asleep or not; `app/gaps.py`): no tick for > 90 s in
market hours with a token older than the gap = gap. On wake: open paper trades checked on 1-min option candles (target/stop/
15:20 hit while asleep → closed at that price/time); replay trades that started in the gap are adopted as COUNTED paper trades.
"Missed (desk off)" now only means before the desk's first start today. Heartbeat in data/alive.json.
Day verdict (user, 2026-12-09): 7 tiles (9:15–9:30, 9:15–10:30, hourly 10:30 … 14:30–15:30); watch-only setups until 15:15
(`observe_until`), counted entries still until 14:00. `day_verdict` in /api/state + card under the tiles + day report: whole
day 9:15–15:30 judged by the same kept-of-swing rule (TRENDY ≥ 35% with side, NEUTRAL 20–35%, CHOPPY < 20%), the hour-by-hour
story, counted/watched/missed trades, and 2–3 rule-based pointers (each counted trade, whether the 10:30 choppy call held). Final at 15:30.
Page order (user, 2026-12-09, one tab): 1 Today so far (day verdict) · 2 Hour by hour (tiles) · 3 Premium pulse · 4 Trades
(action box, stats, a link card to the trade journal) · Charts. Trade journal page `/trades` (`static/trades.html`,
`/api/trades`): every trade oldest first on a timeline, entry→exit, NIFTY sparkline, numbers, why / market / result, filters. Each trade card has a 3-line review (`trade_review` in main.py,
display only): why taken/watched (setup, indicators, entry candle, 1-min), market (that hour's verdict, quality label, pulse
5-min reading at entry via `pulse.side_at` from data/pulse), outcome + verdict (normal loss inside the rules vs warning signs).
Also in the day report under "Trade by trade".
Levels row (user, 2026-12-10): under the header spot: yesterday high / close / low + today open (`levels` in /api/state,
from Groww 5-min index candles) plain; only today open shows the spot's distance. All live "so far" numbers (day so far, live hour, 9:15–10:30
before 10:30) use the live 2-s spot as the last price (`_so_far`), so they match the Today open box; finals use candles.
Live tiles (user, 2026-12-10): no bare timers. 9:15–10:30 box: observing until 9:45, then a running "so far" verdict
(`live_verdict`, same 35% rule, 9:15 → now), final at 10:30 (the choppy-day rule still uses only the final). Hourly boxes:
observing for their first 15 min (`observing`), then "<verdict> so far", final at the hour's end. Display only.
DAY RULES v7 (user, 2026-12-10, golden rules, supersede the watch-only notes above): EVERY setup that passes the rules
is a COUNTED trade, no watch-only: choppy_day.enabled false (verdict still shown), price_action.filter false (still
checked and shown), no ₹ day stop (max_daily_profit/loss_inr 0 = off), no trade count / gap / cool-down limits (0).
Last entry 14:30 HARD (session no_entry_after, observe_until and every setup `until` = 14:30; after it the desk only
watches the market). Every open trade closed at 15:00 HARD (guardrails square_off_at, exits.square_off). Only ONE trade
open at a time (max_open_positions 1); the next is looked for once it's settled. NO "missed" trades (user, 2026-12-10): the journal, report and
tiles list only what the desk itself took; replay rows are not listed (sleep gaps still adopt replay trades as real).
WATCHED = entries 14:31–15:20 (session observe_until), not counted, closed by 15:29 (session observe_square_off). Old configs:
data/research/{rules,guardrails}.before-2026-12-10.yaml.
In-trade rules (user, 2026-12-10, `app/manage.py`, `manage:` in rules.yaml; paper trades, counted + watched; replay
trades are not managed): target +20 → +30 when pulse 1/5/15 ALL on the trade's side AND the current hour's trend
(`trend_now`: live hour box, previous final while observing, 9:15–10:30 so-far before 10:30) is with it; stop stays −20;
once raised it stays. Early exit after 15 min if pulse 5 and 15 are not with the trade, the hour isn't, and the premium
never got above +10. Changes are journaled as `paper_update` (restored on restart). Untested: pulse has no history.
Day archive (user, 2026-12-10, `app/archive.py`): the main screen starts BLANK every morning. `rollover()` in main.py
runs at the first tick of a new IST day: it archives yesterday to data/archive/<date>.json (the /api/trades payload plus
hours, first_hour, opening) and clears desk, replay, pulse and notes. The day is also archived at 15:30, and `backfill()`
rebuilds missed days from the journal and data/catchup on start. Page /history (month → week Mon–Fri → day); a day opens
/trades?date=. Data older than 31 days is pruned (archive, reports, pulse, catchup, glitches, journal lines).
NO USERS / NO LOGIN (user, 2026-12-11, supersedes the 2026-12-10 users + multi-user notes): users, login, logout, the
Users/admin pages and app/users.py are REMOVED. localhost:8000 opens the home page straight away. The gateway runs ONE desk
per instrument for the owner (NIFTY 127.0.0.1:8101 with data/ + .secrets/, BANKNIFTY 8111, SENSEX 8121, NATURALGAS 8131 in
data/inst/<KEY>; `paths.PORT_BASE`, `paths.local_token()` for local_mcp). Desks still only answer the gateway's
DESK_GATEWAY_TOKEN. Only a hosted server with env DESK_PASSWORD asks for that one password (user "admin"); deploy/setup.sh
asks for it. Old data/users/<name> and .secrets/users*.json are left on disk, unused. Each person (e.g. Arpit) runs their own
copy on their own computer. Text below that says "per user" now means "this desk".
RULES v8 (user, 2026-12-11, after a trend day the desk sat out): ROOM RULE REMOVED from P1/P3 (room still computed and
shown). Day range = 9:15–9:35 (`orb_minutes: 20`): high = resistance, low = support, shown in the levels row. New setups:
sr_bounce_ce (low within 10 pts of support, close back above, green body ≥ 10, close in top 30%), sr_breakdown_pe (opens
above support, closes below, red ≥ 15, bottom 30%), sr_reject_pe / sr_breakout_ce mirrored at resistance; vwap_trend_ce/pe
(futures vs VWAP, EMA 9>15>20, Supertrend 5m+15m, EMA-9 pullback reclaim). New operands sup_dist, res_dist, close_pos.
Exits unchanged (±20 option pts). 60-day replay: 357 trades, 57%, ≈ ₹37k after charges, max drawdown −₹10.4k; S/R alone
52%. Old rules: data/research/rules.before-2026-12-11.yaml.
Instruments (user, 2026-12-11: "same system for Bank Nifty, Sensex and Natural Gas, same rules"): `config/instruments.yaml` +
`app/instrument.py`. The gateway runs ONE DESK PER USER PER INSTRUMENT (env DESK_INSTRUMENT; NIFTY = the original desk,
port/data unchanged; others on port + 10·n, data in <desk data>/inst/<KEY>, Groww data token, Trade API key and IP shared,
Live switch / kill switch / journal / history per instrument). Same rules.yaml, every NIFTY-point value × `scale`
(avg 9:15–15:30 range vs NIFTY on 42 Groww sessions: BANKNIFTY 2.85, SENSEX 3.25, NATURALGAS 0.025); only NIFTY was tested.
Contract ids for non-NIFTY come from Groww's instrument.csv (shared cache data/instruments); MCX ids need an MCX_ prefix
and get_ltp answers with the exchange token. NATURALGAS (MCX): no OI analysis/greeks on Groww → chain from get_ltp, IV by
Black-Scholes on the near-month future, R4–R6 skipped (`oi_rules: false`); same 9:15–15:30 hours as the rules (MCX
evening session not watched). Pages carry ?i=<KEY> (static/inst.js patches fetch/links/forms; gateway routes by ?i=, then
Referer, then NIFTY); desks rewrite "NIFTY" in served text to their name and add ?i= to links. Tabs on every page from
gateway /api/overview (desk /api/brief). Dry run: NIFTY tab only. New instrument desks start with Live OFF; live orders
use their exchange/segment (BSE FNO, MCX COMMODITY) and are untested on Groww.
Natural Gas hours (user, 2026-12-11, option A full MCX day): `hours:` in instruments.yaml (NSE/BSE keep NIFTY's defaults in
`inst.HOURS`). NATURALGAS: market 9:00–23:55 (MCX winter; summer close 23:30 from ~mid-March: edit `close`), day range
9:00–9:30, entries 10:00–22:30, square-off 23:00 (counted + live), watched 22:31–23:30 closed 23:45, first-hour tile 9:00–10:00
then hourly tiles to 23:55, day verdict/archive at the close. `inst.rules/guard` rewrite session, setup `until`, exits,
orb_minutes, choppy_day, day_bias, square_off_at; is_market_open, candle cutoff, gaps, expiry time and UI labels
(`S.instrument.hours`, `/api/trades` hours) follow it.
Exchange hours banner (user, 2026-12-11): `exchange_hours` in instruments.yaml → `inst.session(t)` (in /api/brief) → inst.js
draws a banner under the tabs on every page (exchange hours, 🟢 Open now / ⚫ Off hours · opens …, the desk's own entry and
square-off times) and an open / off-hours chip on each tab. NSE/BSE F&O 9:15–15:45 since 2026-12-07 (index contract on its
own expiry day stops 15:30); Groww option candles end 15:40 bar. MCX Natural Gas 9:00–23:55 winter. Holidays not checked.
Static IP guard (user, 2026-12-11, after Arpit's GA005 "No registered IPs found"): Groww checks the registered static IP
only on ORDER calls; Test connection (token + /v1/user/detail) can't see it. Live page shows the current internet IP with
"register exactly this on Groww"; Switch LIVE ON needs the tick "I have registered <ip>" (`live.confirm_ip`, creds
`ip_confirmed`). New live entries are skipped (paper) unless ip_confirmed == current IP. A GA005 / "registered IP" rejection
(`live.ip_rejected`) switches Live OFF on ALL of that user's desks (live.json gets `why`) and clears the confirmation.
Segment check (user, 2026-12-11): `live.account_check` reads Groww /v1/user/detail (active_segments CASH/FNO/COMMODITY,
nse_enabled, bse_enabled; read-only) on Test connection, on Switch LIVE ON (refused if missing) and every 30 min while Live
is ON; saved in <desk data>/groww_account.json. Desk needs SEG on EXCH (NIFTY/BANKNIFTY FNO+NSE, SENSEX FNO+BSE, NATURALGAS
COMMODITY). Missing → live entries skipped (paper), Live page red box, banner/tab "segment off" warning.
Balance check (user, 2026-12-11): `live.account_check` also reads Groww GET /v1/margins/detail/user (read-only): F&O desks
fno_margin_details.option_buy_balance_available, NATURALGAS a commodity option-buy field if present else clear_cash (Groww
docs list none). Live checklist step 4 (8 steps now): Live ON refused and new live entries skipped (paper) below
`live.MIN_BALANCE` ₹10,000; suggestion per desk `live.SUGGEST` (NIFTY 15–20k, BANKNIFTY 20k+, SENSEX 10–20k, NATURALGAS
20–30k). Refreshed on Test, Live ON and every 30 min while Live is ON; tabs show "low balance" while Live is on.
Trading controls (user, 2026-12-11): header = [■ Stop trading / ▶ Start trading] first; ONLY while started: [📝 Paper | ⚡ Live]
(one at a time). Stop trading = HARD stop per desk: new signals skipped (no paper, no watched, no live), Live switched OFF
(/api/kill); open trades still managed to their exit. Start trading resumes in Paper. Paper = POST /api/mode {mode:paper}
(Live off); Live only via the /live checklist (7 checks). Tabs show stopped / paper / LIVE per desk.
Home page (user, 2026-12-11): gateway `/` without ?i= ALWAYS renders the home page (never a desk): greeting by name and time
of day, thought of the day, discipline tags, SEBI F&O loss facts (FY26 87.7% lost, ₹91,685 cr, ≈₹1.17 lakh avg; FY25 91%),
desk cards with checkboxes (first visit of the day ticks the markets open now; /home is the same page) → POST /home saves
per user per day in data/desk_select.json → /?i=<first>. Tabs (inst.js) show only the chosen desks
(+ the one open) and a big 🏠 Choose desks button. Unchosen desks are only hidden: they keep running/trading.
Home page look (user, 2026-12-11, final): NO pictures and NO music (user removed them). Text-only Apple-style hero: date,
greeting, "Today is your day" line, a carousel of 6 thoughts (`QUOTES` in gateway.py, original lines, each with an emoji picture on a
gradient; slides by itself every 6 s, dots, pause on hover, swipe on phones; no button needed), a "My promise for today" chip row, then desk cards and the SEBI risk boxes. static/home holds only the user's
own gitignored files.
Market-hours controls (user, 2026-12-11): Start/Stop trading and Paper/Live exist only from 15 min before the exchange
opens until it closes (`inst.session` can_trade / phase open|preopen|closed, PREOPEN_MIN 15: NSE/BSE from 9:00, MCX from
8:45). Off hours the desk header shows "Off hours · opens … · buttons at …" instead, tabs/home cards drop the stopped/paper
chip (a LIVE switch is still shown), and /api/kill refuses START off hours (409); STOP is always accepted (safety).
Home page by phase (`_phase` in gateway.py): closed (night/early morning: QUOTES_REST, weekend: QUOTES_WEEKEND "have a great
weekend"), mcx (only Natural Gas open: QUOTES_MCX + "Commodity time" + commodity news), preopen ("Get ready" + countdown), open.
News (user, 2026-12-11, all kinds): `NEWS_GROUPS` tabs: Top stories (newest of all), Indian markets,
Commodities, Crypto, Forex, Policy & world (Finance Minister, US President, RBI/Fed); the live market's tab comes second. Status card lists each exchange's next open and when Start trading unlocks, with a live countdown. Commodity news = Google
News RSS headlines for natural gas / gold / silver (user asked, 2026-12-11), refreshed every 30 min by the gateway
(`news_loop`), stock-tip headlines filtered, READING ONLY: never used by rules or signals (Groww stays the only market data).
Hosted mode (user, 2026-12-09: free cloud server, use from phone): `app/server_mode.py`, on only when env DESK_PASSWORD is
set (Mac unchanged): password + signed session cookie on every route, gzip, Groww "paste-back" login (Groww's shared
client only allows http://localhost:52155/oauth/callback, so the user pastes that address into /auth/paste).
Dockerfile + deploy/setup.sh (Oracle Cloud Always Free Mumbai = deploy/ORACLE.md, user's choice 2026-12-10, reserved IP =
future Groww static IP; setup opens 80/443 in Oracle Ubuntu's iptables; also Google Cloud Always Free e2-micro, Docker + Caddy HTTPS on <ip>.sslip.io, data in
/opt/desk-data). Guide: deploy/README.md. No python-multipart/cryptography (no 3.15 builds): forms parsed by hand,
token file chmod 600 on the VM disk. Multi-user is NOT built (one desk = one Groww account).
RULES S05 (user, 2026-12-13, supersedes v8 setups; Set 1 work (score/Fib/Greeks/chart exits, /backtest page, combo
research) was REMOVED and kept only in `git stash` "backup 2026-12-13 …"; workbooks stay in docs/): setups P3 calm
pullback, SRR sr_bounce_ce/sr_reject_pe, SRB sr_breakout_ce/sr_breakdown_pe, A trend_pullback, B orb_breakout, SC
call/put_confluence, every one with room ≥ 100; P1, VWAP trend and C removed (old file data/research/rules.before-2026-12-13.yaml).
Chosen from 523,264 combinations on 120 Groww days (docs/NIFTY_rule_combinations_6m.xlsx tab S05; blend check
docs/NIFTY_C143_S05_blend.xlsx): 256 trades, 54% targets, ≈ ₹88k/lot, drawdown −₹7.3k, 7/7 months. The desk Engine with
this rules.yaml fires on the same 1,236 setup candles as the study. `chain.filter: false` (R4–R6 shown, never block;
scalp off), `chain.strike_pick: delta` (|delta| nearest 0.55 in 0.35–0.70, premium cap), manage (pulse +30 / early exit) off.
EXITS (`app/exits.py`, `exits.sl` / `exits.target` / `exits.trend_day`): stop 25% of entry premium; target decided at
entry: trend day WITH the trade (9:15→signal net ≥ 35% of the day's range, CALL up / PUT down) → first resistance on the
option's own 5-min chart (swing high / today's high from catchup's cached contract candles) between +25% and +60%, none →
+25%; otherwise +25%. pct or points units. The % exits were NOT in the S05 test (it used −25 pts / chart target).
LOTS (`sizing:` in rules.yaml): mode fixed (lots 1) or capital (whole lots capital_inr buys at the entry premium, floor,
max_lots cap, 0 lots = trade skipped; capital_from groww = Live-page balance < 1 h old). Lots flow into live orders
(live.py qty = lots × Groww lot); guardrails max_lots_per_trade still applies. BUY box and trade review show why.
SETTINGS POP-UP (user, 2026-12-13): ⚙ Settings at the top right of the desk header (static/settings.js, `<dialog id=setDlg>`):
Lot size (Fixed + lots / Capital + amount or Groww balance + max lots, with a live lot example), Target (unit % or pts;
trend day: first CE/PE chart level with at least / at most / fallback, or a fixed number; choppy/neutral fixed target;
trend-day threshold), Stop loss (% or pts). GET/POST /api/settings (`app/settings.py`) write ONLY those lines of
config/rules.yaml (comments kept, validated, atomic) — one file for every instrument desk. The desk re-reads rules.yaml
every tick: a save applies to the next trade, no restart; an open trade keeps its stop/target. The pop-up also shows
"today so far" (TRENDY UP/DOWN / NEUTRAL / CHOPPY from 9:15 → live spot) and which target a new CALL / PUT would get now,
refreshed every 10 s. Saves are journaled as `settings`; with Live ON the page asks to confirm.
NIFTY ONLY (user, 2026-12-13): BANKNIFTY, SENSEX and NATURALGAS have `enabled: false` in config/instruments.yaml:
`instrument.keys()` = enabled desks only, so the gateway starts just the NIFTY desk (ports stay fixed by ORDER index),
tabs show NIFTY only, the home page shows the others greyed "⏸ Paused · NIFTY only for now". Their config, data
(data/inst/<KEY>) and Live switch files are kept; set enabled: true and restart run.bat to bring one back.
TRAILING STOP (user, 2026-12-13): `exits.trailing` {enabled, start 10, distance 10, step 5, tight 5} in option POINTS, a
checkbox + fields in ⚙ Settings (default OFF). Only TREND-DAY trades (target from the chart/trend rule) trail; choppy /
neutral-day trades keep the fixed target and stop. A trailing trade does not exit at the first chart level (T1, kept as
`t1_premium`): stop → entry after +start, then `distance` under the highest premium in `step` steps (never down),
`tight` under the high once T1 is passed; target = the trend_max ceiling. `exits.trail_update` runs in Desk.mark (live
LTP, journaled as paper_update) and in the catch-up replay (5-min option candles: stop checked on the low, then trailed on
the high). Exit reason "trailing stop (+x option pts)". LIVE: Groww's OCO keeps the original stop as a safety net; the
trailing exit goes out as the desk's normal exit (cancel OCO + market SELL), so its price depends on the desk tick.
SETTINGS SIMPLIFIED (user, 2026-12-13, supersedes the pop-up / sizing / trailing details above): pop-up = Lot size radio
Fixed (lots per trade) | Capital (no fields: capital = today's Groww option-buy balance from the Live check, else guardrails
capital_inr; whole lots, capped at guardrails max_lots_per_trade); Target = one "Fixed target" in option points (choppy /
neutral day; trend day overrides it at runtime with the first CE/PE chart level, at least the fixed target, at most
exits.target.trend_max 60) + an info text; Stop loss = option points only; Trailing = checkbox + "trail by N points"
(exits.trailing {enabled, points}: no-loss after +N, then N under the high, step 1, N/2 after T1). rules.yaml sizing has
only mode + lots; sl/target units are points.
TRADE POP-UP (user, 2026-12-13: "we don't want to miss a trade if the automatic order fails"): every COUNTED trade the desk
takes pops up on the desk page (static/tradepop.js, fed by `trade_alerts` + `feed_alert` in /api/state, app/main.py):
🟢 CALL SIDE · BUY CE (green) / 🔴 PUT SIDE · BUY PE (red), strike, expiry + Groww symbol, buy premium, stop loss ₹ (pts),
target ₹ (pts + why), lots × lot size, Copy order, plus a Mac notification (`_notify`). User 2026-12-13 (2): NO flashing
(no tab-title blink, no blinking bar, card rebuilt only when its text changes); ✕ close button; a pop-up once shown stays
until closed (even if the trade closes or data comes back). Sound (user, 2026-12-13 (3)): normal entry/exit = ONE chime;
continuous alarm (burst every 1.3 s) ONLY when automation failed (action manual: order failed/skipped/not sent, SELL
failed), and a failure pop-up jumps in front; closing stops it at once. The "Groww data stopped" (feed) pop-up
(user, 2026-12-14) rings 5 s only and closes itself after 15 s (FEED_RING_MS / FEED_SHOW_MS in tradepop.js). Practice-day pop-ups clear
when the practice day starts/ends;
if the browser blocks audio the card says "click here once" (first click anywhere unlocks it).
Order status per trade: placed (Groww took it) · manual (Live ON but failed / skipped / not sent within 30 s, or the SELL
failed 3×: blinking red "PLACE IT MANUALLY") · pending · paper. EXIT pop-up when a trade closes ("if you bought it by hand,
SELL now"); "Groww data stopped" pop-up when market data stops in market hours (no token, desk error, no data > 90 s).
Acknowledged per trade+phase in localStorage; entries older than 30 min and exits older than 15 min don't pop on page load.
S05 stays the desk's rule set (user, 2026-12-13, after the 6-month study research/s05/, docs/NIFTY_S05_combinations_Jun-Dec.xlsx).
TIMES (user, 2026-12-13, supersede 9:35 / 14:30 / 15:00 above): 9:15–9:20 observe only; counted entries from the 9:20
candle close to 14:45 (session no_entry_before/after, every setup `until`, inst.HOURS first_entry/last_entry); every open
trade closed at 15:15 HARD (guardrails square_off_at, exits.square_off, HOURS square_off). Day range stays 9:15–9:35
(orb_minutes 20), so S/R, breakout and ORB setups can only fire from 9:35. Watched 14:46–15:20, closed 15:29. S05 was
tested with the old times. Old files: data/research/{rules,guardrails}.before-2026-12-13-times.yaml.
BUTTONS ALWAYS ON (user, 2026-12-13, supersedes "Market-hours controls" above): Start/Stop trading and Paper/Live show at
every hour, also at night and weekends, so the Groww Live connection (token, IP, segment, balance) can be tested the
evening before. `inst.session()` returns can_trade True always (`market_can_trade` keeps the old 15-min-before-open
value); /api/kill accepts START any time. Entries still follow the rules' session times, so nothing trades off hours.
OPENING SCALP (user, 2026-12-15, after a 9:15–9:50 fall the desk missed): setups opening_scalp_ce/pe in rules.yaml,
`watch_only: true` = shown + paper-tracked as WATCHED, never counted, never a live order, never a pop-up. 9:15 candle sets
the colour (`first_body`), a later 5-min candle the same colour with body ≥ 15, close in the top/bottom 30%, close beyond
the previous candle's high/low (`prev_high`/`prev_low`) and beyond EMA 9; candles 9:20–10:25 (not_before 09:25, until
10:30; a watch-only setup stops at its `until`), `max_per_day: 1`, no room rule. Per-setup overrides `chain` (ATM: delta
nearest 0.5 in 0.35–0.65) and `exits` (SL 15 / T 25 option pts, `target.trend: fixed`). Watched and counted trades no longer
block each other (one open at a time within each group). Test (135 Groww days, research script in scratch): 101 trades,
45% targets, +₹12,398/lot, drawdown −₹4,661; the plain "break the FIRST candle" version lost money. Room rule kept on the
6 S05 setups (before 10:15: room-ok signals +₹47k, room-blocked −₹21k). Old file data/research/rules.before-2026-12-15-opening-scalp.yaml.
Opening scalp card (user, 2026-12-15): "⚡ Opening scalp · watch only" box right under the expiry banner, above "Today so far" (`scalp` in /api/state,
`scalp_box` in main.py, renderScalp in app.js): the window, today's watched scalp trade (desk's own, else the catch-up
replay's, marked "from today's replay"), and during 9:20–10:30 each side's checks met x/5 with what's missing. Positions
now carry `setup`.
Cache-busting: when changing static/app.js bump the ?v= in static/index.html; another session may have changed it (2026-12-15: it was 20261214d, so the scalp card stayed invisible in Chrome).
Opening scalp 1:2 (user, 2026-12-15, later): stop 15 / target 30 option pts, up to 2 a day (one open at a time), candles
9:20–10:20 (`until: "10:25"`). Test: 125 trades, 39% targets, +₹15,441/lot, drawdown −₹5,552, both halves positive.
The desk may take a 2nd scalp on the candle where the 1st exited (the test skipped that candle). Old file
data/research/rules.before-2026-12-15-scalp-1to2.yaml.
OPENING SCALP COUNTED (user, 2026-12-15, final; supersedes watch-only / max 2 / 10:25 above): from 16 Dec the scalp is a
normal COUNTED setup (`scalp: true`, no watch_only): paper trade, live order when Live is ON, trade pop-up. 9:15 + 9:20
candles are only watched; entries on candles closing 9:30–10:20 (not_before 09:30, until 10:20; a scalp setup stops at
its `until`), NO daily limit, SL 15 / T 30 (1:2), ATM (delta nearest 0.5). ONE trade open at a time shared with S05 (S05
unchanged). Same candle with several setups → `Engine.prioritise` (rules.py): with the day's trend (9:15 open → close)
first, then the scalp, then rules order; `priority_why` on the hit. Test 9:30–10:20, 135 days: 127 trades, 41% targets,
+₹22,142/lot, drawdown −₹6,410, both halves positive; one strike OTM and both-sides versions were worse. Engine fires on
the same 181 candles as the study. Old file data/research/rules.before-2026-12-15-scalp-counted.yaml.
Scalp v3 (user, 2026-12-15, latest): EMA 9 REMOVED from opening_scalp_ce/pe ("EMA lags; judge the trend by the candles").
Instead the previous candle ALSO broke its previous high (CALL) / low (PUT) with no lower low / higher high (operands
`prev2_high`/`prev2_low`) = a continuous move. Rest unchanged (9:15 colour, body ≥ 15, close top/bottom 30%, close beyond
the previous candle, 9:30–10:20, no limit, ATM, SL 15 / T 30, counted). Test: 76 trades, 42% targets, +₹16,462/lot,
drawdown −₹6,227, both halves positive; engine = study on 99 candles. Replay rows are frozen once closed
(data/catchup/<date>.json): after a same-day rule change, remove stale rows there. Old file
data/research/rules.before-2026-12-15-scalp-noema.yaml.
FINAL TIMES (user, 2026-12-15, supersede the scalp/S05 start times above): scalp entries from the 9:20 candle close (9:25)
to 10:20 (`not_before: "09:25"`; operand `run_up`/`run_down` = previous candle also broke its previous high/low, the 9:15
candle counts as the start; replaces the prev2 conditions). S05: every S05 setup `not_before: "09:30"`; session
no_entry_before 09:25 (inst.HOURS first_entry 09:25). Day range KEPT 9:15–9:35 (orb_minutes 20): the user suggested
9:15–9:30, but on 135 days it cost ≈ ₹26k (28 early trades −₹14.7k); S05 from 9:30 vs 9:20 = identical results.
Scalp from 9:25 test: 91 trades, 41% targets, +₹15,553/lot (the 9:25 entries alone: 18 trades, −₹1,088). Engine = study
on 117 candles. Handover PDF updated (scalp section 3b, times). Old file data/research/rules.before-2026-12-15-scalp-noema.yaml.
INDICATOR SETUP (user, 2026-12-15: "if 80% of indicators, price action and the morning sentiment agree, take the trade, ATM"):
setups indicators_ce/pe, COUNTED, `votes: {need: 9, max_opposite: 1}` (core strength meter, MACD + volume excluded) + candle
body ≥ 10, close top/bottom 30%, close beyond the previous candle + operand `day_eff` ((close − 9:15 open) / day range so far)
≥ 0.35 / ≤ −0.35; ATM (delta 0.5), SL 25 / T 25 fixed, 9:30–14:45; priority after scalp and S05. Test 135 days alone: 163
trades, 60%, +₹66,856/lot, dd −₹7,815, both halves positive; 8 of 10 or the meter without price action/trend lost money in
Jun–Sep. All three together (one at a time): 476 trades ≈ ₹1,03,500. Engine = study on 359 candles. Premium-holding idea
(premium holds near the buy price 3–5 min, target = its last high) can't be back-tested (no expired option history); to test
on data/pulse after ~20 days. PDF docs/Nifty_Desk_How_It_Decides.pdf (make_decides_pdf.py). Old file
data/research/rules.before-2026-12-15-indicators.yaml.
STEP STOP (user, 2026-12-15): `exits.step_stop {enabled: true, points: 15}` (`exits.step_apply`, `trail` mode "step" in
`trail_update`): only trades whose target came from the trend-day rule (target_kind chart/trend); every +15 option pts
reached the stop rises 15 (+15 → buy price, +30 → +15 …), target unchanged; exit reason shows as "trailing stop". Test
(1-min BS premiums, 135 days): ₹1,00,504 → ₹1,07,800, both halves better. Tested and REJECTED: 2-candle (10-min) early cut
(−8…−15, all ≤ baseline), target +10 when near it fast (Jun–Sep worse), step stop on every trade (Oct–Dec worse; user
wants it on bigger targets only). Scalp exits unchanged. Old file data/research/rules.before-2026-12-15-step-stop.yaml.
EARLY CUT (user, 2026-12-15: "cut the loss early by price action, don't give the full stop"): `exits.cut.enabled` +
`trading.trade_broken` in Desk.mark (also runs in the catch-up replay): S05 + indicator trades (not scalp), on each 5-min
close after entry while the premium is below the buy price: entry candle's low (CALL; PUT high) broken AND (Supertrend 5m
against OR NIFTY back past today's 9:15 open) → exit at the LTP, reason "early cut (…)". Live: desk exit = cancel OCO + SELL.
135-day study: ₹1,07,800 → ₹1,18,200, both halves better, 104 cuts avg −14.6 pts. Desk replay 10 Nov–15 Dec: ₹29,921 →
₹31,093; 14 Dec worse (a cut trade would have hit target). Single checks (EMA 9 lost, 2 candles against, strong candle
against, any 2 of 7) all lost money. Step stop fixed to targets > the fixed +25 only. Old file
data/research/rules.before-2026-12-15-early-cut.yaml.
