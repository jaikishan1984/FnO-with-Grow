# Nifty Options Desk

Localhost FastAPI app for intraday NIFTY option signals, with Groww's official MCP server
(`https://mcp.groww.in/mcp/`, OAuth) as broker and data source.

## Run
`./run.sh` starts it on http://localhost:8000. Python 3.15 venv in `.venv`; the official `mcp` SDK doesn't build on 3.15,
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
- `app/main.py`: API + background loop (1s dry run, 10s market open, 30s otherwise); /api/dryrun/*
- `static/`: dashboard (TradingView Lightweight Charts v4 from unpkg)
- `config/rules.yaml` (rules, editable via the nifty-rules skill), `config/guardrails.yaml` (user-owned),
  `config/groww_tools.yaml` (Groww tool mapping, filled after the user authorizes)

## Safety rules for Claude in this repo
- Claude never places, approves, modifies or cancels orders, and never calls Groww order tools. Orders only
  happen when the user clicks Approve, in `paper` or `live_approval` mode.
- Don't edit `config/guardrails.yaml` (mode, limits, kill switch) unless the user asks for that exact change.
- Don't type Groww credentials/OTP/PIN. The user logs in on groww.in.
- Fully automated live trading is deliberately not implemented. Discuss with the user before adding it.
  Automation exists only for PAPER (`mode: paper` + `auto_trade: true`): the desk takes/closes simulated trades and
  writes `data/reports/<date>.md`. Live orders would need the separate Groww Trade API (paid subscription, own API key;
  the MCP server has no order tool); the user plans to authorize live trading after a few paper days (asked 2026-12-07).
- Describe signals relative to the user's rules. No personalised investment advice.

## Skills
`groww-connect` (setup/auth/tool mapping), `nifty-rules` (rules → yaml + backtest), `signal-review` (explain a signal).
Agent: `nifty-signal-analyst` (read-only).

Rules source: Google Sheet "Nifty Options Buying Trade rules- raw" (R1–R20). Same-candle 9/15 EMA cross is the
user's deliberate strict choice. Relaxations happen only when the user asks.
