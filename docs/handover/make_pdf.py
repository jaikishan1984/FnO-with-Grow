"""Builds docs/Nifty_Desk_Handover.pdf: a 2-page plain-language guide to the desk (rules S05, exits, lots,
guardrails, the trade pop-up, things to watch). Run: python docs/handover/make_pdf.py (needs reportlab)."""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

def _font(name: str, *paths: str) -> None:
    """Mac paths first, then Windows (C:/Windows/Fonts): the PDF can be rebuilt on either."""
    for f in paths:
        if Path(f).exists():
            pdfmetrics.registerFont(TTFont(name, f))
            return
    raise SystemExit(f"no font found for {name}: {paths}")


F, W = "/System/Library/Fonts/Supplemental/", "C:/Windows/Fonts/"
_font("U", F + "Arial Unicode.ttf", W + "arial.ttf")                 # body text (→, ≥)
_font("B", F + "Arial Bold.ttf", W + "arialbd.ttf")
_font("R", "/System/Library/Fonts/SFNS.ttf", W + "segoeui.ttf")      # only for the ₹ sign
pdfmetrics.registerFontFamily("U", normal="U", bold="B", italic="U", boldItalic="B")

OUT = Path(__file__).resolve().parents[1] / "Nifty_Desk_Handover.pdf"
INK, MUTE, GREEN, RED, BLUE, AMBER = (colors.HexColor(c) for c in ("#1d1d1f", "#6e6e73", "#1f9d4c", "#d93025", "#0a5bd3", "#b25e00"))
LINE = colors.HexColor("#d2d2d7")

body = ParagraphStyle("b", fontName="U", fontSize=8.6, leading=11.2, textColor=INK)
small = ParagraphStyle("s", parent=body, fontSize=7.6, leading=9.6, textColor=MUTE)
cell = ParagraphStyle("c", parent=body, fontSize=8.2, leading=10.4)
h1 = ParagraphStyle("h1", fontName="B", fontSize=17, leading=20, textColor=INK)
h2 = ParagraphStyle("h2", fontName="B", fontSize=10.5, leading=13, textColor=BLUE, spaceBefore=6, spaceAfter=2)
bullet = ParagraphStyle("bl", parent=body, leftIndent=10, bulletIndent=1)


def P(t, s=body):
    return Paragraph(t.replace("₹", "<font name='R'>₹</font>"), s)


def B(items):
    return [Paragraph(t.replace("₹", "<font name='R'>₹</font>"), bullet, bulletText="•") for t in items]


def table(rows, widths, head=True, zebra=True):
    data = [[P(c, cell) if isinstance(c, str) else c for c in r] for r in rows]
    t = Table(data, colWidths=widths)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
          ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
          ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2f2f7"))]
    t.setStyle(TableStyle(st))
    return t


def box(flows, color, bg):
    t = Table([[flows]], colWidths=[180 * mm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1.2, color), ("BACKGROUND", (0, 0), (-1, -1), bg),
                           ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


S = []
# ── PAGE 1 ─────────────────────────────────────────────────────────────────────────────────────────────────────
S += [P("NIFTY Options Desk: how it trades", h1),
      P("Handover guide · rule set <b>S05</b> + <b>opening scalp</b> · entries 9:25–14:45, close 15:15 · brokers Groww / Dhan · 15 Dec 2026 · open the desk at <b>http://localhost:8000</b>", small), Spacer(1, 5)]

S += [P("1. What the desk does, in one paragraph", h2),
      P("The desk watches NIFTY all day using <b>Groww data only</b>. Every 5 minutes, when a candle closes, it checks a "
        "fixed list of setups. If one matches, it <b>buys one option</b>: a <font color='#1f9d4c'><b>CALL (CE)</b></font> "
        "when it expects NIFTY to go <b>up</b>, a <font color='#d93025'><b>PUT (PE)</b></font> when it expects NIFTY to go "
        "<b>down</b>. It never sells options first. It sets a stop loss and a target at once and closes the trade by "
        "itself. <b>Only one trade is open at a time.</b>")]

S += [P("2. Timings (every trading day, Mon–Fri)", h2),
      table([["Time", "What happens"],
             ["Before 9:15", "Open the desk, click <b>Authorize with Groww</b> (30–40 min early is fine). Without it the desk is blind."],
             ["9:15 – 9:25", "<b>Watching only</b>: the 9:15 candle sets the scalp side."],
             ["9:25 – 10:20", "<b>Opening scalp</b> entries (section 3b)."],
             ["9:30 – 14:45", "<b>S05 trades</b> whenever a setup matches (no limit on how many, <b>one trade open at a time</b> for scalp and S05 together). The <b>day range</b> is 9:15–9:35 (high = <b>resistance</b>, low = <b>support</b>), so setups that need it start from 9:35."],
             ["14:45", "<b>Last new entry.</b> After this the desk only watches; any “watched” trades are shown dimmed and not counted."],
             ["15:15", "<b>Every open trade is closed</b>, win or lose (hard rule)."]],
            [26 * mm, 154 * mm])]

S += [P("3. When it takes a trade: the 6 setups (S05)", h2),
      P("All setups are checked on the 5-minute chart. <b>Every setup also needs “room”</b>: NIFTY must still have at least "
        "<b>100 points</b> of normal daily movement left in the trade's direction (based on today's high/low and the last "
        "10 days' average range). CALL rules are below; the PUT rule is the exact mirror image (down instead of up).", body),
      Spacer(1, 2),
      table([["Setup", "CALL when… (PUT = the opposite)"],
             ["<b>Calm pullback</b>", "Trend is up (Supertrend 5-min green), NIFTY dips a little, and the dip candle is small and quiet (not a big crash candle)."],
             ["<b>Support bounce</b><br/>(resistance reject for PUT)", "NIFTY comes within 10 pts of <b>support</b>, then closes back above it with a green candle of 10+ pts that closes in the top 30% of the candle."],
             ["<b>Breakout</b><br/>(breakdown for PUT)", "A candle that opened inside the day range closes <b>above resistance</b> with a strong green body (15+ pts), closing near its high."],
             ["<b>Trend pullback</b>", "Strong uptrend: averages lined up (EMA 9 &gt; 15 &gt; 20), Supertrend 5-min and 15-min green, NIFTY futures above VWAP, trend strength ADX ≥ 25, RSI 55–72."],
             ["<b>Opening-range breakout</b>", "Same strong-uptrend checks, NIFTY closes above the 9:15–9:35 high, but is not already stretched too far."],
             ["<b>Confluence</b>", "The 9:15–9:30 opening was bullish, Supertrend 5-min and 15-min green, above EMA 20, EMA 9 &gt; 15, RSI above 50 and rising."]],
            [38 * mm, 142 * mm]),
      P("MACD, volume and the market-mood boxes are display only; they never block a trade.", small),
      P("3b. Opening scalp (9:25–10:20, counted like every trade, no room rule)", h2),
      P("The <b>9:15 candle's colour</b> sets the side (red = PUT, green = CALL). A later 5-min candle the same colour with a body of "
        "<b>15+ pts</b>, closing in its bottom 30% (PUT) / top 30% (CALL), that <b>breaks the previous candle's low</b> (PUT) / high (CALL), "
        "while the previous candle had also broken the one before it (one continuous move, no reversal; no EMA, it lags). "
        "<b>ATM</b> strike, <b>stop 15 / target 30</b> option points (1:2), no daily limit. If a scalp and an S05 setup fire on the "
        "same candle, the one with the day's trend (9:15 open → now) wins, then the scalp. Test (135 days): 91 trades, 41% hit "
        "+30, ≈ ₹15,500/lot after charges. Purple <b>Opening scalp</b> box on the desk.", body)]

S += [P("4. Which option, how many lots", h2)]
S += B(["<b>Expiry:</b> the nearest weekly NIFTY expiry (Tuesday).",
        "<b>Strike:</b> S05 = slightly in-the-money (delta nearest 0.55, 0.35–0.70); scalp = ATM. Premium <b>₹250 or less</b>.",
        "<b>Lots:</b> <b>1 lot</b> (65 qty). Settings → “Capital”: as many lots as the balance buys, max <b>2</b>."])

S += [P("5. How S05 exits (OPTION premium points; scalp: stop 15 / target 30; all closed at 15:15; trailing OFF)", h2),
      table([["Exit", "Rule", "Example: bought at ₹200"],
             ["<font color='#d93025'><b>Stop loss</b></font>", "<b>25 points</b> below the buy price.", "Stop at ₹175 → loss ₹25 × 65 = ₹1,625 + charges"],
             ["<font color='#1f9d4c'><b>Target (normal day)</b></font>", "<b>25 points</b> above the buy price.", "Target ₹225 → profit ₹1,625 before charges"],
             ["<font color='#1f9d4c'><b>Target (trend day)</b></font>",
              "NIFTY moved strongly the trade's way since 9:15 (≥ 35% of the day's range): first resistance on the option's 5-min chart, +25 to +60.", "₹225 to ₹260"]],
            [36 * mm, 88 * mm, 56 * mm])]

S.append(PageBreak())

# ── PAGE 2 ─────────────────────────────────────────────────────────────────────────────────────────────────────
S += [P("6. If the automatic order fails: the TRADE POP-UP", h2),
      P("Groww can go down, the login can expire, the internet can drop, or Groww can reject an order. So <b>every trade the "
        "desk takes pops up on the screen</b> (one short chime) and <b>stays there, without flashing, until you close it</b> (X at the top right, or the button), plus a Mac notification. <b>If the automatic order FAILED, an alarm rings continuously until you close the pop-up.</b> It shows everything "
        "needed to place it yourself in the Groww app:")]
pop = table([[P("<font color='#ffffff'><b>GREEN header = CALL SIDE · BUY CE</b></font>", ParagraphStyle("g", parent=cell, alignment=TA_CENTER)),
              P("<font color='#ffffff'><b>RED header = PUT SIDE · BUY PE</b></font>", ParagraphStyle("r", parent=cell, alignment=TA_CENTER))]],
            [90 * mm, 90 * mm], head=False)
pop.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), GREEN), ("BACKGROUND", (1, 0), (1, 0), RED), ("LINEBELOW", (0, 0), (-1, -1), 0, colors.white)]))
S += [Spacer(1, 2), pop, Spacer(1, 2),
      table([["The pop-up shows", "", "The coloured bar at the bottom tells you what to do", ""],
             ["Strike", "e.g. NIFTY 15 Dec 26350 CE + Groww symbol", "<font color='#1f9d4c'><b>Placed</b></font>", "Groww took the order. Nothing to do."],
             ["Buy at", "the premium the desk used", "<font color='#d93025'><b>PLACE IT MANUALLY</b></font> (red)",
              "Live is ON but the order failed / was skipped / not sent in 30 s. <b>Buy it yourself now</b> in Groww, then set the same stop and target."],
             ["Stop loss", "₹ price and points (red)", "<b>Paper</b>", "Live is OFF: the desk only practises. Place it yourself only if you want it real."],
             ["Target", "₹ price, points, and why (green)", "<b>Pending</b>", "Being sent to Groww; wait a few seconds."],
             ["Quantity", "lots × 65", "", ""]],
            [22 * mm, 56 * mm, 38 * mm, 64 * mm])]
S[-1].setStyle(TableStyle([("SPAN", (0, 0), (1, 0)), ("SPAN", (2, 0), (3, 0))]))
S += B(["<b>Copy order</b> copies the whole order as one line. <b>X (top right), Got it or I placed it</b> closes the pop-up; the sound stops at once. If the browser blocks sound, the pop-up says so: click it once.",
        "<b>EXIT pop-up:</b> when the desk closes a trade it pops “EXIT · SELL …”. If you bought by hand, <b>sell it in Groww then</b>.",
        "<b>“Groww data stopped” pop-up</b> (orange): the desk can't see the market (login expired, error, or no data for 90 s), "
        "so it <b>cannot find new trades</b>. It rings for 5 seconds and closes by itself after 15 seconds. Click Authorize with Groww again and watch NIFTY in the Groww app.",
        "The screen pop-up needs the desk page open in a browser; the Mac notification works even if it isn't."])

S += [P("7. Guardrails (safety limits)", h2),
      table([["Limit", "Setting"],
             ["Mode", "<b>Paper</b> (practice) unless someone switches LIVE on. Real orders need the <b>/live</b> page checklist."],
             ["Trades open at once", "<b>1</b>"],
             ["Lots per trade", "1 (Settings can allow up to the maximum of <b>2</b>)"],
             ["Premium per option", "max <b>₹250</b>"],
             ["Day profit / loss stop, trades per day, cool-down", "<b>None</b> (removed on 10 Dec). Every valid setup is traded."],
             ["Stop trading button", "<b>Hard stop</b>: no new trades, Live switched off. Open trades still exit by their rules."],
             ["Square-off", "<b>15:15</b> every day"]],
            [52 * mm, 128 * mm])]

S += [P("8. Going LIVE (real money)", h2)]
S += B(["Only the account owner switches Live on, on the <b>/live</b> page: paste the Groww TOTP token and secret, register the "
        "<b>exact</b> internet (static) IP shown there on Groww, F&amp;O segment active, Groww balance at least <b>₹10,000</b> "
        "(₹15–20k suggested). Test connection places no order.",
        "Live orders: BUY at market, then Groww holds the stop loss and target (OCO). The desk sells when its own exit fires.",
        "If the internet IP changes, Groww rejects orders (GA005): the desk switches Live <b>OFF</b> and pops up the trade for manual entry.",
        "<b>Broker: Groww or Dhan</b> (drop-down at the top; locked while Live is ON). Dhan: Client ID + 24-h token (or PIN + TOTP) "
        "on /live, Data API plan ₹499/month, static IP on Dhan; a live trade = one <b>Super Order</b> (BUY + target + stop, "
        "INTRADAY). Untested with real Dhan orders (docs/DHAN.md)."])

S += [KeepTogether([P("9. Please pay attention to", h2), box(B([
    "<b>Log in to Groww every morning before 9:15</b> (Authorize with Groww). An expired login = no data = no trades.",
    "Keep the Mac awake, the internet on and the desk page open in a browser during 9:15–15:15.",
    "<b>At 15:15 open the broker's app and check that every position is closed.</b> Groww live orders are NRML: a position the desk "
    "fails to close <b>stays open overnight</b> (Dhan's are INTRADAY: Dhan squares them off itself).",
    "If you place a trade by hand, <b>you</b> must also place its stop loss and target, and close it by 15:15.",
    "If the premium has already moved far from “Buy at”, it is not the same trade any more; the rules were tested at the desk's price.",
    "<b>Losses are normal.</b> In the 6-month test nearly half of the trades did not reach the target; the profit came from targets "
    "being hit a little more often. Tuesday (expiry day) premiums move very fast.",
    "Past results: S05 on 22 Jun–11 Dec 2026, 256 trades, 54% hit target, about ₹88,000 profit per lot, worst "
    "fall ₹7,300, every month positive (tested with the old 9:35–14:30 entries, 15:00 close). <b>This is a backtest, not a promise.</b> SEBI: about 9 in 10 F&amp;O traders lose money.",
    "Market holidays are not checked by the desk. New? Use the <b>Practice day</b> button first (fake data, no orders).",
]), AMBER, colors.HexColor("#fff7e8"))])]

S += [Spacer(1, 4), P("The desk shows signals from fixed rules; it is not investment advice. Rules file: config/rules.yaml · "
                      "limits: config/guardrails.yaml · trade journal: /trades · past days: /history.", small)]


def footer(c, d):
    c.saveState()
    c.setFont("U", 7)
    c.setFillColor(MUTE)
    c.drawRightString(A4[0] - 15 * mm, 9 * mm, f"NIFTY Options Desk · handover · page {d.page} of 2")
    c.restoreState()


if __name__ == "__main__":  # make_decides_pdf.py imports the fonts/helpers from here without rebuilding this PDF
    doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm, bottomMargin=14 * mm,
                            title="NIFTY Options Desk: handover", author="NIFTY Options Desk")
    doc.build(S, onFirstPage=footer, onLaterPages=footer)
    print(OUT)
