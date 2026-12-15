"""Builds docs/Nifty_Desk_How_It_Decides.pdf (user, 2026-12-15): a 2-page explanation for Jai and Arpit of HOW the desk
decides: market read (trend), indicators, price action, timing, entry, exit, and how results get improved.
Run: python docs/handover/make_decides_pdf.py (needs reportlab). Shares fonts/helpers with make_pdf.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.platypus import KeepTogether, PageBreak, SimpleDocTemplate, Spacer  # noqa: E402

import make_pdf as M  # noqa: E402  (registers fonts; building the handover there is guarded below)
from make_pdf import AMBER, BLUE, GREEN, RED, B, P, body, box, h1, h2, small, table  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "Nifty_Desk_How_It_Decides.pdf"
G = lambda t: f"<font color='#1f9d4c'><b>{t}</b></font>"  # noqa: E731
R_ = lambda t: f"<font color='#d93025'><b>{t}</b></font>"  # noqa: E731

S = []
# ── PAGE 1: how an entry is decided ───────────────────────────────────────────────────────────────────────────
S += [P("How the desk decides: entry, exit, and getting better", h1),
      P("For Jai and Arpit · rules as of 15 Dec 2026 (opening scalp + S05 + indicator setup) · NIFTY weekly options, Groww data only · "
        "everything below is what the code does today, not a promise of profit", small), Spacer(1, 4)]

S += [P("1. Four questions on every closed 5-minute candle", h2),
      P("The desk never guesses mid-candle. When a 5-min candle closes it asks, in order:", body),
      table([["#", "Question", "How the desk answers it"],
             ["1", "<b>Which way is the market going?</b> (trend)",
              "Opening scalp: the <b>colour of the 9:15 candle</b> plus a run of candles each breaking the last. "
              "S05: <b>Supertrend</b> (5-min, some setups also 15-min), <b>EMA 9/15/20</b> order, <b>ADX ≥ 25</b> with +DI/−DI, "
              "NIFTY futures vs <b>VWAP</b>, <b>RSI</b> zone, or the 9:15–9:30 opening candles. Indicator setup: <b>9 of 10</b> core "
              "indicators agree <b>and</b> NIFTY has kept ≥ 35% of today's range that way since 9:15 (morning sentiment)."],
             ["2", "<b>Is THIS candle the moment?</b> (price action)",
              "A real candle in the trade's direction: body size in points, where it closed in its range (top/bottom 30%), "
              "and whether it <b>broke something</b>: the previous candle, the 9:15–9:35 high/low, or a dip to EMA 9."],
             ["3", "<b>Is there still room to run?</b>",
              "S05 only: NIFTY must still have <b>≥ 100 pts</b> of a normal day's move left that way (today's high/low vs the "
              "10-day average range). The scalp skips this: it wants a quick 30 option points, not a full-day move."],
             ["4", "<b>Am I free to trade?</b>",
              "Only <b>one trade open at a time</b> (scalp and S05 together), inside the time window, Start trading ON. "
              "If two setups fire on the same candle, the one <b>with the day's trend</b> (9:15 open → now) wins; then scalp, S05, indicators."]],
            [7 * mm, 45 * mm, 128 * mm])]

S += [P("2. The day, minute by minute", h2),
      table([["Time", "What the desk is doing"],
             ["9:15 – 9:25", "<b>Watching.</b> The 9:15 candle decides the scalp side (red = PUT, green = CALL). The 9:20 candle may already confirm it."],
             ["9:25 – 10:20", "<b>Opening scalp</b> hunts a continuous move. S05 joins from <b>9:30</b>."],
             ["9:35", "The <b>day range</b> (9:15–9:35 high = resistance, low = support) is fixed; level setups and the opening-range breakout can now fire."],
             ["9:30 – 14:45", "<b>S05</b> (6 setup families) and the <b>indicator setup</b>: no limit on trades, one open at a time. <b>14:45 = last entry.</b>"],
             ["15:15", "<b>Everything still open is closed</b>, win or lose."]],
            [24 * mm, 156 * mm])]

S += [P("3. The three playbooks (PUT = exact mirror of CALL)", h2),
      table([["Setup", "Trend read", "Price-action trigger (the candle that fires it)", "Why it should work"],
             ["<b>Opening scalp</b><br/>9:25–10:20", "9:15 candle colour; previous candle also broke the one before (no EMA: it lags)",
              "Body ≥ 15 pts, closes in the top 30%, <b>closes above the previous candle's high</b>",
              "Early momentum often continues 1–3 candles; 1:2 needs only 1 win in 3"],
             ["<b>Indicators + price action</b><br/>9:30–14:45", "<b>9 of 10</b> core indicators CALL (≤ 1 against) + NIFTY kept ≥ 35% of the day's range going up",
              "Green body ≥ 10 pts, top 30%, <b>closes above the previous candle's high</b>", "Indicators, candle and the day all agree; ATM"],
             ["<b>Trend pullback</b> (S05)", "EMA 9 > 15 > 20, Supertrend 5m + 15m up, futures > VWAP, ADX ≥ 25, +DI > −DI, RSI 55–72",
              "Dip to EMA 9, then a green candle above the previous high", "Buy the dip inside a proven trend"],
             ["<b>Opening-range breakout</b>", "Same trend checks (Supertrend 15m)", "Close above the 9:15–9:35 high, not more than 1.5 ATR from EMA 20",
              "Breakout with the trend, without chasing"],
             ["<b>Confluence</b>", "9:15–9:30 opening candles bullish, Supertrend 5m + 15m up, above EMA 20, EMA 9 > 15",
              "RSI above 50 and rising", "Opening, trend and momentum all agree"],
             ["<b>Calm pullback</b>", "Supertrend 5m up", "Dip touched EMA 9, then a <b>small, quiet</b> green candle (≤ 0.79 ATR) above the prior high",
              "A calm dip = sellers weak"],
             ["<b>Support bounce</b>", "(the level is the trend read)", "Low within 10 pts of support, closes back above, green ≥ 10 pts, top 30%",
              "Buyers defend the day's low"],
             ["<b>Breakout</b>", "(the level)", "Opened at/below resistance, closes above it, green ≥ 15 pts, top 30%",
              "Resistance broken by a strong candle"]],
            [27 * mm, 50 * mm, 62 * mm, 41 * mm]),
      P("<b>Indicators alone are not enough:</b> 8 of 10 agreeing, on its own, lost money in Jun–Sep; they need the candle and the "
        "day's trend with them, and they lag at the open (15 Dec 9:25: only 2 of 10 said PUT during a 130-pt fall), which is "
        "what the scalp is for. <b>Shown only, never deciding:</b> MACD, futures volume, STRONG/NORMAL/WEAK, option-chain PCR / OI / IV, "
        "hourly tiles, the 1-minute check.", small)]

S.append(PageBreak())

# ── PAGE 2: option, exit, results, improving ROI ─────────────────────────────────────────────────────────────
S += [P("4. Which option it buys", h2)]
S += B(["<b>Expiry:</b> nearest weekly (Tuesday). <b>Lots:</b> 1 (65 qty) unless Settings → Capital (max 2).",
        "<b>Scalp and indicator setup: ATM</b> (delta nearest 0.50): fastest per NIFTY point. One strike OTM tested worse.",
        "<b>S05: slightly in-the-money</b> (delta nearest 0.55, allowed 0.35–0.70), premium ≤ ₹250. Never far OTM: cheap OTM "
        "options can 10× on a big day but mostly expire near zero."])

S += [P("5. How it exits (option premium points)", h2),
      table([["", "Stop loss", "Target", "Also"],
             ["<b>Opening scalp</b>", R_("−15 pts"), G("+30 pts") + " (1:2, same every day)", "15:15 close"],
             ["<b>Indicator setup</b>", R_("−25 pts or early cut*"), G("+25 pts") + " (fixed)", "15:15 close"],
             ["<b>S05, normal day</b>", R_("−25 pts or early cut*"), G("+25 pts"), "15:15 close"],
             ["<b>S05, trend day with the trade</b>", R_("−25 or early cut*, then steps up"),
              G("first resistance on the option's own 5-min chart") + ", between +25 and +60",
              "every +15 reached, the stop rises 15 (₹80 buy: ₹95 → stop ₹80, ₹110 → ₹95)"]],
            [40 * mm, 22 * mm, 66 * mm, 52 * mm]),
      P("Live (Groww): BUY at market, then Groww holds the stop and target together (OCO); the desk sells at 15:15 or on its own exit. "
        "Trailing stop exists but is OFF. Every entry and exit pops up on the screen; a failed order rings until closed. "
        "Tested and rejected (15 Dec): a 2-candle early cut, and stretching targets +10 when they come fast.", small),
      P("<b>* Early cut</b> (S05 + indicator trades, not the scalp): while the trade is in loss, on a 5-min close, if NIFTY breaks "
        "the <b>entry candle's low</b> (PUT: high) <b>and</b> the trend agrees (Supertrend 5m turned against, or NIFTY back past "
        "the 9:15 open), the desk sells now instead of waiting for −25. 135 days: ₹1,07,800 → ₹1,18,200, cuts average −14.6 "
        "pts. One sign alone (lost EMA 9, a red candle, 2 candles against) cut good trades and lost money.", small)]

S += [P("6. What the numbers say (1 lot, after charges, Groww history; backtests, not promises)", h2),
      table([["", "Trades", "Hit target", "Break-even needs", "Profit", "Worst fall"],
             ["<b>S05</b> (22 Jun – 11 Dec, old 9:35–14:30 times)", "256", "54%", "≈ 52% (1:1 + charges)", "≈ ₹88,000", "−₹7,300"],
             ["<b>Opening scalp</b> (135 days, Jun – Dec)", "91", "41%", "≈ 36% (1:2 + charges)", "≈ ₹15,500", "−₹8,100"],
             ["<b>Indicator setup</b> (135 days, alone)", "163", "60%", "≈ 52% (1:1 + charges)", "≈ ₹66,900", "−₹7,800"],
             ["<b>All three together</b>, one at a time (135 days)*", "476", "55% win", "", "≈ ₹1,03,500", "−₹25,100"]],
            [62 * mm, 16 * mm, 20 * mm, 34 * mm, 24 * mm, 24 * mm]),
      P("* same simulation for all three (S05 with fixed ±25 exits): S05 alone ₹39,100, + scalp ₹57,700, + indicators ₹1,03,500; "
        "Jun–Sep +₹15,500, Oct–Dec +₹88,000. The edges are <b>thin</b> and Oct–Dec was kinder than Jun–Sep: losing streaks of "
        "4–6 trades are normal, so one rule is never changed because of one bad day.", body)]

S += [P("7. Today (15 Dec) as a worked example", h2)]
S += B(["<b>9:25:</b> big red breakdown, but the 9:20 candle had not broken the 9:15 low (missed by 1.9 pts), so the run wasn't "
        "continuous yet: no scalp. <b>9:50</b> PUT scalp → +30 in 5 min; <b>9:55</b> PUT scalp → −15 (bounce). Net +15 pts.",
        "S05: 12:00 PUT −25.8, 12:35 CALL −25.1, 12:50 CALL +25 (target), 14:25 CALL bought at ₹18.55 → closed ₹0.35 at 15:15. "
        "Day −₹2,864 (scalps were not live yet today).",
        "<b>Lesson found:</b> on expiry afternoon a ₹18.55 option with a 25-pt stop has <b>no working stop</b> (it can't fall below 0), "
        "and time decay took it to zero. Candidate fix: on expiry day, a stop in % for cheap premiums or no S05 entries after ~13:30. "
        "To be tested on history before it changes anything."])

S += [KeepTogether([P("8. How the desk improves your return, day by day", h2), box(B([
    "<b>After every day:</b> replay the day candle by candle, list every loss and every big move with no trade, and name the exact "
    "rule that caused it (as done for 15 Dec above).",
    "<b>Every fix is tested on all 135+ days</b> and must make money in <b>both</b> Jun–Sep and Oct–Dec, with no bigger worst fall. "
    "Fixes that only win on the last 2–3 days are rejected: today's 9:25 scalp entries alone were breakeven on history.",
    "<b>You decide.</b> The desk never changes its own rules; each change comes to you with the numbers, then goes live, is journaled, "
    "and the old rules file is kept.",
    "<b>Premium charts (your idea):</b> a premium that holds near the buy price for 3–5 min without decaying, with the target at "
    "its last high. Groww keeps no price history for expired weekly options, so it can't be back-tested yet; the desk records "
    "ATM/ITM CE and PE premiums every 2 s (data/pulse, since 9 Dec) and will test it after ~20 trading days.",
    "<b>Done 15 Dec:</b> step stop on bigger targets (+₹7,300 on 135 days) and the early cut (+₹10,400). <b>Next to test:</b> (1) the expiry-day stop above; (2) the desk sometimes reads a candle before Groww finalises it (12:35 "
    "PUT on 14 Dec); (3) a lower room rule for S05 after 10:15; (4) 2 lots on trend days only.",
]), AMBER, colors.HexColor("#fff7e8"))])]

S += [Spacer(1, 3), P("Signals come from fixed, tested rules; this is not investment advice. SEBI: about 9 in 10 individual "
                      "F&amp;O traders lost money (FY25). Rules: config/rules.yaml · journal: /trades · history: /history.", small)]


def footer(c, d):
    c.saveState()
    c.setFont("U", 7)
    c.setFillColor(M.MUTE)
    c.drawRightString(195 * mm, 8 * mm, f"NIFTY Options Desk · how it decides · page {d.page} of 2")
    c.restoreState()


doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm, bottomMargin=13 * mm,
                        title="NIFTY Options Desk: how it decides", author="Nifty Options Desk")
doc.build(S, onFirstPage=footer, onLaterPages=footer)
print(OUT)
