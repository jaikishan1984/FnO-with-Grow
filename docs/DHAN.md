# Dhan (DhanHQ API v2) as the desk's second broker

Research done 2026-12-14 from Dhan's official docs (https://dhanhq.co/docs/v2/ → https://docs.dhanhq.co/api/v2/, full
export `https://docs.dhanhq.co/docs-export.md`, generated 2026-11-25) and Dhan's instrument list
(`api-scrip-master-detailed.csv`, downloaded 2026-12-14). Nothing here was tried against the real Dhan API: the desk's
Dhan code is tested only against a fake Dhan server (`tests/fake_dhan.py`).

## What the desk uses, at a glance

| Desk need | Groww (today) | Dhan |
|---|---|---|
| Data login | OAuth to Groww's MCP server | Client ID + access token (24 h) |
| NIFTY 1/5/15-min candles | MCP `fetch_historical_candle_data` (INDEX) | `POST /v2/charts/intraday`, securityId `13`, `IDX_I`, `INDEX` |
| NIFTY futures 5-min candles (volume) | MCP, "Nifty futures" | same endpoint, near-month `FUTIDX` id, `NSE_FNO` |
| Option contract 1/5-min candles | MCP, contract symbol, FNO | same endpoint, option id, `NSE_FNO`, `OPTIDX` |
| OI / PCR / walls | `get_open_interest_analysis` | `POST /v2/optionchain` (every strike: OI, volume, LTP) |
| Greeks / IV | `get_greeks_for_fno_contract` | same option-chain answer (`greeks`, `implied_volatility`) |
| Live prices | `get_ltp` | `POST /v2/marketfeed/ltp` / `quote` |
| Order login | Trade API key + TOTP secret | same Dhan access token (or PIN + TOTP secret → new token) |
| Entry | BUY MARKET NRML | Super Order: BUY MARKET with target + stop legs, `INTRADAY` |
| Broker-held target/stop | OCO (smart order) | the Super Order's TARGET_LEG / STOP_LOSS_LEG |
| Raise target | modify OCO | `PUT /v2/super/orders/{id}` legName `TARGET_LEG` |
| Desk exit | cancel OCO + SELL what's held | cancel TARGET/STOP legs + SELL MARKET what `positions` says is held |
| Segment check | `/v1/user/detail` | `GET /v2/profile` (+ DH-903 errors) |
| Balance check | `/v1/margins/detail/user` | `GET /v2/fundlimit` → `availabelBalance` (sic) |
| Static IP | required for orders | required for orders (`/v2/ip/setIP`, 7-day lock) |
| Cost | free | Trading APIs free; **Data APIs ₹499/month** (Pro ₹999) |

## 1. Authentication

- Every call: header `access-token: <JWT>`; data calls (quotes, option chain) also send `client-id: <Dhan client ID>`.
  Base URL `https://api.dhan.co/v2`. Sandbox `https://sandbox.dhan.co/v2` (orders only, separate sandbox token from
  cloud.dhanhq.co; no data endpoints).
- **Access token from Dhan Web** (simplest): web.dhan.co → Profile → *Trading & Data APIs* → *Generate Access Token*.
  Valid **24 hours**. Optional Postback URL.
- **Renew**: `GET /v2/RenewToken` (headers `access-token`, `dhanClientId`) → a new token for another 24 h. Only works while
  the token is still active; an expired token can't be renewed.
- **TOTP generation** (fully automatic): after *Setup TOTP* on Dhan Web,
  `POST https://auth.dhan.co/app/generateAccessToken?dhanClientId=…&pin=…&totp=…` → `{dhanClientId, dhanClientName,
  dhanClientUcc, givenPowerOfAttorney, accessToken, expiryTime}`. Needs the Dhan **PIN** and a fresh TOTP code. Dhan Cloud
  docs say a token can be generated at most once every 2 minutes.
- **API key + secret (OAuth-like consent)**: key/secret valid 12 months. `POST https://auth.dhan.co/app/generate-consent?
  client_id=…` (headers `app_id`, `app_secret`) → `consentAppId` (max 25 a day) → browser
  `https://auth.dhan.co/login/consentApp-login?consentAppId=…` → redirect `{redirect_URL}/?tokenId=…` →
  `POST https://auth.dhan.co/app/consumeApp-consent?tokenId=…` → `accessToken`, `expiryTime`. Still a 24-h token, and it
  needs a browser login each day, so the desk does not use it.
- **Desk choice**: the Live page takes the Client ID and either (a) a pasted access token, renewed automatically with
  RenewToken while it is still valid, or (b) PIN + TOTP secret so the desk makes a new token by itself (like Groww's TOTP
  login). Everything is saved in `.secrets/dhan.json` (chmod 600, git-ignored, never printed).

## 2. Market data (needs the Data API subscription)

- **Data APIs need an active Data API plan: ₹499/month + GST** (Data APIs Pro ₹999). Without it: `DH-902` / code `806`.
  Trading APIs are free for every Dhan user.
- **Candles**: `POST /v2/charts/intraday` `{securityId (string), exchangeSegment, instrument, interval "1"|"5"|"15"|"25"|"60",
  oi "true"|"false", fromDate, toDate}` (dates `YYYY-MM-DD`; at most 90 days per call, 5 years back). Answer: parallel
  arrays `open, high, low, close, volume, timestamp (epoch s), open_interest`. NIFTY index = securityId `13`, `IDX_I`,
  instrument `INDEX`. Daily candles: `POST /v2/charts/historical` (`toDate` not inclusive).
- **LTP / quote**: `POST /v2/marketfeed/ltp` | `/ohlc` | `/quote`, body `{"IDX_I":[13], "NSE_FNO":[42528, …]}` (integer
  ids), answer `data.<segment>.<id>.last_price` (`quote` adds `volume`, `oi`, `net_change`, depth). Up to 1,000 ids per call,
  **1 request per second** across all three.
- **Option chain**: `POST /v2/optionchain` `{UnderlyingScrip: 13, UnderlyingSeg: "IDX_I", Expiry: "YYYY-MM-DD"}` →
  `data.last_price` (spot) and `data.oc["25800.000000"].ce|pe` = `{last_price, oi, previous_oi, volume, implied_volatility,
  greeks{delta, theta, gamma, vega}, security_id, top_bid/ask…}` for **every** strike. Expiries:
  `POST /v2/optionchain/expirylist` → `data: ["YYYY-MM-DD", …]`. **1 request per 3 s** per underlying/expiry.
  Richer than Groww: greeks for all strikes, not just ATM ±4. PCR = Σ put OI ÷ Σ call OI (computed by the desk).
- Data error codes: 800 server, 804 too many instruments, 805 too many requests, 806 not subscribed, 807 token expired,
  808 auth failed, 809 token invalid, 810 client id invalid, 811 bad expiry, 812 bad date, 813 bad securityId, 814 bad request.

## 3. Orders (free; static IP required)

- **Place**: `POST /v2/orders` `{dhanClientId, correlationId (≤30, a-zA-Z0-9-_), transactionType BUY|SELL, exchangeSegment
  NSE_FNO, productType CNC|INTRADAY|MARGIN|MTF, orderType MARKET|LIMIT|STOP_LOSS|STOP_LOSS_MARKET, validity DAY|IOC,
  securityId, quantity, price, triggerPrice}` → `{orderId, orderStatus}`. F&O: `INTRADAY` (auto square-off by Dhan) or
  `MARGIN` (carry forward = Groww's NRML).
- **Status**: `GET /v2/orders/{id}` → `orderStatus` (TRANSIT, PENDING, PART_TRADED, TRADED, REJECTED, CANCELLED, EXPIRED,
  CLOSED/TRIGGERED for super orders), `averageTradedPrice`, `filledQty`, `omsErrorCode`, `omsErrorDescription`.
  `GET /v2/orders/external/{correlation-id}`, `GET /v2/orders` (order book), `GET /v2/trades` (trade book),
  `PUT /v2/orders/{id}` (modify a pending order), `DELETE /v2/orders/{id}` (cancel).
- **Super Order** (bracket: entry + target + stop, optional trailing): `POST /v2/super/orders` `{dhanClientId,
  correlationId, transactionType, exchangeSegment, productType, orderType LIMIT|MARKET, securityId, quantity, price,
  targetPrice, stopLossPrice, trailingJump}`. Modify: `PUT /v2/super/orders/{id}` with `legName` ENTRY_LEG (whole order,
  only while PENDING/PART_TRADED) or, **after the entry is TRADED, TARGET_LEG (`targetPrice`) / STOP_LOSS_LEG
  (`stopLossPrice`, `trailingJump`)**. Cancel: `DELETE /v2/super/orders/{id}/{ENTRY_LEG|TARGET_LEG|STOP_LOSS_LEG}`. Book:
  `GET /v2/super/orders` (legs under `legDetails`).
- **Conditional orders** (`POST /v2/alerts/orders`: up to 15 orders when a price/indicator condition on a stock or index
  is met) and **forever orders (GTT single / OCO)** also exist; the docs export does not detail forever orders' product
  types. The Super Order is the documented bracket for "buy now, target + stop held by Dhan", so the desk uses it as
  Dhan's equivalent of Groww's OCO.
- **Positions**: `GET /v2/positions` → `[{securityId, tradingSymbol, exchangeSegment, productType, positionType
  LONG|SHORT|CLOSED, netQty, buyAvg, sellAvg, dayBuyQty, daySellQty, …}]`. `DELETE /v2/positions` exits everything (the
  desk never calls it).
- **Funds**: `GET /v2/fundlimit` → `{availabelBalance (typo is Dhan's), sodLimit, collateralAmount, receiveableAmount,
  utilizedAmount, blockedPayoutAmount, withdrawableBalance}`.
- **Profile**: `GET /v2/profile`: token validity and account setup. The docs don't list its fields; Dhan's SDK shows
  `activeSegment` (e.g. "Equity, Derivative, Currency, Commodity"), `dataPlan`, `dataValidity`, `tokenValidity`. The desk
  reads them if present and otherwise relies on Dhan's `DH-903` ("segments not activated") on the order itself.
- Errors: `{errorType, errorCode, errorMessage}`. DH-901 token invalid/expired, DH-902 no Data API plan / no trading
  access, DH-903 account (segment not active), DH-904 rate limit, DH-905 bad input, DH-906 order error, DH-907 data error,
  DH-908 server, DH-909 network, DH-910 other. Order rejections also carry `omsErrorDescription`.
- Rate limits: orders 10/s (7,000 a day), data 5/s (100,000 a day), quotes 1/s, option chain 1 per 3 s, others 20/s.

## 4. Static IP (orders only)

- `POST /v2/ip/setIP` `{dhanClientId, ip, ipFlag PRIMARY|SECONDARY}`, `PUT /v2/ip/modifyIP`, `GET /v2/ip/getIP` →
  `{primaryIP, secondaryIP, modifyDatePrimary, modifyDateSecondary}`. Or on Dhan Web.
- Mandatory "as per the new SEBI and exchange guidelines" for placing, modifying and cancelling orders (orders, super
  orders, forever, kill switch, exit-all). Not needed for data, order status or trades. **Each person needs their own
  unique static IP; once set it can't be changed for 7 days.** A home Wi-Fi IP usually changes: buy a static IP from the ISP
  or run the desk on a cloud VM with a reserved IP (deploy/ORACLE.md).
- The same exchange rule applies to Groww. Note: NSE's circular of 20 Nov 2026 limits static-IP API access for retail
  clients to "tech-savvy" self-coding clients; whether a given account qualifies is between the user and the broker. The
  desk does not solve this; it only checks the IP like it does for Groww.
- The docs don't name the error code for an order from an unregistered IP: the desk treats any order error whose text
  mentions a static / whitelisted / registered IP as an IP rejection (Live OFF on every desk, like Groww's GA005).

## 5. Instrument list (security IDs)

- `https://images.dhan.co/api-data/api-scrip-master-detailed.csv` (≈ 38 MB; compact: `api-scrip-master.csv`;
  one segment: `GET /v2/instrument/{exchangeSegment}`). Detailed columns: `EXCH_ID, SEGMENT, SECURITY_ID, ISIN, INSTRUMENT,
  UNDERLYING_SECURITY_ID, UNDERLYING_SYMBOL, SYMBOL_NAME, DISPLAY_NAME, INSTRUMENT_TYPE, SERIES, LOT_SIZE, SM_EXPIRY_DATE,
  STRIKE_PRICE, OPTION_TYPE, TICK_SIZE, EXPIRY_FLAG, …`.
- NIFTY options: `EXCH_ID=NSE, SEGMENT=D, INSTRUMENT=OPTIDX, UNDERLYING_SYMBOL=NIFTY`, e.g.
  `35028, NIFTY-Dec2026-20000-CE, "NIFTY 22 DEC 20000 CALL", LOT_SIZE 65.0, SM_EXPIRY_DATE 2026-12-22, STRIKE_PRICE
  20000.00000, OPTION_TYPE CE`. NIFTY futures: `INSTRUMENT=FUTIDX` (e.g. 58875 NIFTY-Dec2026-FUT, expiry 2026-12-29).
  Indices: `SEGMENT=I`: NIFTY 13, BANKNIFTY 25, SENSEX 51 (BSE).
- The desk maps its own contract names (Groww style `NIFTY26D2226000CE`) to Dhan ids through expiry + strike + side, so
  rules, journal and pop-ups look the same on both brokers. Cached once a day in `data/instruments/dhan-<date>.csv`.

## 6. How the desk mirrors a trade on Dhan (app/dhan.py + app/live.py)

1. Desk takes a counted paper trade, Live ON, broker Dhan, every check ✓ → **Super Order**: BUY MARKET `INTRADAY`, lots ×
   lot size, `targetPrice` / `stopLossPrice` = the paper trade's, `trailingJump 0`, `correlationId D<id>E1`.
2. Entry leg `TRADED` → the paper trade adopts `averageTradedPrice`; target and stop shift by the slippage and the
   TARGET_LEG / STOP_LOSS_LEG are modified to the shifted prices (= Groww's "OCO placed at fill").
3. In-trade rule raises the target → TARGET_LEG modified.
4. Desk exit (early exit, square-off, trailing stop) → TARGET_LEG and STOP_LOSS_LEG cancelled, then SELL MARKET
   `INTRADAY` for **only** what `GET /v2/positions` says is still held (`netQty` of that security; never short).
5. Target/stop hit at Dhan (position `netQty` 0) → the paper trade closes at the last SELL fill from the order book.
6. `INTRADAY` (not `MARGIN`): if the desk can't close a position, Dhan's own intraday square-off closes it before the
   market shuts instead of carrying it overnight (Groww needs NRML for its OCO, Dhan's Super Order doesn't).
7. Same guards as Groww: Stop trading / Live OFF / changed IP / missing segment / balance < ₹10,000 → no new live entry;
   exits always go out; trade pop-up asks for manual placement when automation fails.

## 7. Not confirmed / risks

- Profile field names (taken from the SDK, not the docs); the exact IP-rejection error code.
- Whether cancelling one Super Order exit leg also cancels the other (the desk cancels both and ignores "already gone").
- Super Order with MARKET entry: the docs' sample is LIMIT; MARKET is an allowed `orderType`, `price` sent as 0.
- Rate limits: quotes 1/s means the desk's 2-s price refresh (spot + options) is two calls spaced ≥ 1 s apart; the chain
  refresh (20 s) is far inside 1 per 3 s.
- Nothing was run against api.dhan.co. First real use = the user's own first live day, like Groww.
