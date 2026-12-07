---
name: groww-connect
description: Start the Nifty Options Desk on localhost, get the user to authorize Groww's official MCP server (mcp.groww.in) via OAuth, discover Groww's tools and map them in config/groww_tools.yaml. Use when setting up, reconnecting, troubleshooting Groww login/401s, or switching the data source to Groww.
---

# Connecting the desk to Groww

Groww's official MCP server: `https://mcp.groww.in/mcp/`. It uses OAuth 2.1: PKCE plus dynamic client
registration at `api.groww.in`, with login on `groww.in`. The desk implements this in `app/groww_oauth.py`
and talks MCP via `app/mcp_client.py`. Tokens live only in `.secrets/` (gitignored, chmod 600).

## Steps

1. Start the desk: `./run.sh` (or the `nifty-desk` launch config). Open http://localhost:8000.
2. **The user** clicks **Authorize with Groww** and logs in on groww.in themselves. Never type their
   credentials, OTP or PIN, and never complete the login for them.
3. Discover tools: `curl -s localhost:8000/api/groww/tools`. Show the user the tool names and descriptions.
4. Map tools in `config/groww_tools.yaml`:
   - `candles`: index OHLC tool; template args with `{symbol} {interval} {interval_minutes} {start} {end}`.
   - `option_chain`: template args with `{underlying} {expiry}`.
     Test each with `POST /api/groww/call {"tool": ..., "arguments": {...}}` (read-only passthrough; order-type tools
     are refused) and confirm `app/groww_data.py:parse_candles` / `parse_chain` understand the payload; extend them if not.
     Also update `GrowwMock` so the dry run keeps mimicking the real payload exactly.
   - `ltp`, `positions`: read tools, same process.
   - `place_order`: **only map it after the user explicitly says so.** Template args with
     `{contract} {strike} {expiry} {option_type} {quantity} {transaction_type} {product} {order_type}`;
     the exact trading-symbol format must come from Groww's option chain / instrument tool.
     Don't test order tools.
5. Check the header chip says `data: Groww live`. There is no other data source by design.

## Troubleshooting
- 401 / "Authorize again": token expired. The user re-clicks Authorize.
- Registration error: delete `.secrets/groww_client.json` and retry. Check the redirect URI is
  `http://localhost:52155/oauth/callback` (Groww hands out a shared client that only allows its fixed list of redirect URIs; the desk runs a forwarder on 52155 → /auth/callback).
- Groww may require an active Trade API subscription on the account for some tools.
