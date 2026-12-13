"""Set 1 trade flow -> PDF (reportlab). Usage: python set1_pdf.py <out.pdf>"""
import sys
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether)
from reportlab.graphics.shapes import Drawing, Rect, String, Line, Polygon

pdfmetrics.registerFont(TTFont("A", "C:/Windows/Fonts/arial.ttf"))
pdfmetrics.registerFont(TTFont("AB", "C:/Windows/Fonts/arialbd.ttf"))
from reportlab.pdfbase.pdfmetrics import registerFontFamily
registerFontFamily("A", normal="A", bold="AB", italic="A", boldItalic="AB")

INK, MUTE, LINE = colors.HexColor("#1d1d1f"), colors.HexColor("#6e6e73"), colors.HexColor("#d2d2d7")
BLUE, GREEN, RED, AMBER = colors.HexColor("#0a64c8"), colors.HexColor("#1e8e3e"), colors.HexColor("#c5221f"), colors.HexColor("#b06000")
FILL = {"start": colors.HexColor("#eef4fc"), "gate": colors.HexColor("#fff8e6"), "act": colors.HexColor("#eaf6ee"),
        "end": colors.HexColor("#fdecea")}
EDGE = {"start": BLUE, "gate": AMBER, "act": GREEN, "end": RED}

H1 = ParagraphStyle("h1", fontName="AB", fontSize=20, leading=24, textColor=INK, spaceAfter=4)
SUB = ParagraphStyle("sub", fontName="A", fontSize=10, leading=14, textColor=MUTE, spaceAfter=10)
H2 = ParagraphStyle("h2", fontName="AB", fontSize=13, leading=17, textColor=INK, spaceBefore=12, spaceAfter=5)
P = ParagraphStyle("p", fontName="A", fontSize=9.5, leading=13.5, textColor=INK, spaceAfter=4)
SM = ParagraphStyle("sm", fontName="A", fontSize=8.5, leading=11.5, textColor=MUTE, spaceAfter=3)
CELL = ParagraphStyle("c", fontName="A", fontSize=8.8, leading=11.6, textColor=INK)
CELLB = ParagraphStyle("cb", parent=CELL, fontName="AB")


def flow():
    """Vertical flowchart: gates (amber) send 'No' to the right-hand 'skip' rail."""
    steps = [
        ("start", "1. Every closed 5-min candle, 09:35 – 14:30", "Trading started (not stopped), no trade already open"),
        ("gate", "2. Setup: VWAP trend (CALL or PUT)", "Futures vs VWAP · EMA 9 > 15 > 20 · Supertrend 5m + 15m · EMA-9 pullback reclaim"),
        ("gate", "3. Weekly CPR filter", "CALL: close > weekly TC  ·  PUT: close < weekly BC"),
        ("gate", "4. Market score gate (17 factors)", "Score ≥ 70 toward the side · Supertrend agrees · ≤ 1 against · prev candle ≥ 27.5"),
        ("gate", "5. Fibonacci check on NIFTY", "Pullback 23.6–100 % of a ≥ 30-pt leg, close back beyond the 38.2 % level"),
        ("act", "6. Pick the strike by Greeks", "|delta| 0.35–0.70, premium ≤ ₹250; rank delta-0.55 / theta / liquidity / gamma / spread"),
        ("gate", "7. Fibonacci check on the premium", "Same test on the option's own 5-min candles (no clear swing = not blocking)"),
        ("act", "8. Plan the exits", "Stop −25 option pts (fixed) · target from chart levels: +30 base, +20 … +60"),
        ("act", "9. BUY 1 lot (paper; live only if Live is ON)", "Market order, then target / stop held at the broker (OCO)"),
        ("act", "10. Manage the trade", "Target moves OUT on a trend day (T1, then T2) · early exit if the market turns"),
        ("end", "11. Exit", "Target hit · stop hit · early exit · 15:00 square-off  →  look for the next trade"),
    ]
    W, bw, bh, gap = 170 * mm, 128 * mm, 14 * mm, 4.4 * mm
    Hh = len(steps) * (bh + gap)
    d = Drawing(W, Hh)
    x0 = 0
    railx = bw + 18 * mm
    for n, (kind, title, sub) in enumerate(steps):
        y = Hh - (n + 1) * (bh + gap) + gap
        d.add(Rect(x0, y, bw, bh, rx=6, ry=6, fillColor=FILL[kind], strokeColor=EDGE[kind], strokeWidth=1.2))
        d.add(String(x0 + 8, y + bh - 15, title, fontName="AB", fontSize=10.2, fillColor=INK))
        d.add(String(x0 + 8, y + 5.5, sub, fontName="A", fontSize=7.6, fillColor=MUTE))
        if n < len(steps) - 1:   # arrow down
            cx = x0 + bw / 2
            d.add(Line(cx, y, cx, y - gap + 2, strokeColor=INK, strokeWidth=1))
            d.add(Polygon([cx - 3, y - gap + 4, cx + 3, y - gap + 4, cx, y - gap], fillColor=INK, strokeColor=INK))
            if kind == "gate":
                d.add(String(cx + 4, y - gap + 1.2, "yes", fontName="A", fontSize=7, fillColor=GREEN))
        if kind == "gate":       # 'no' to the rail
            my = y + bh / 2
            d.add(Line(x0 + bw, my, railx, my, strokeColor=RED, strokeWidth=0.9, strokeDashArray=[3, 2]))
            d.add(String(x0 + bw + 3, my + 2.5, "no", fontName="A", fontSize=7, fillColor=RED))
    top = Hh - 2 * (bh + gap) + gap + bh / 2
    bot = Hh - 7 * (bh + gap) + gap + bh / 2
    d.add(Line(railx, top, railx, bot, strokeColor=RED, strokeWidth=0.9, strokeDashArray=[3, 2]))
    lx = railx + 3
    for k, t in enumerate(["SKIP —", "no trade on", "this candle;", "check again", "on the next", "5-min candle"]):
        d.add(String(lx, (top + bot) / 2 + 22 - k * 10, t, fontName="AB" if k == 0 else "A", fontSize=8, fillColor=RED))
    return d


def table(rows, widths, head=True):
    data = [[Paragraph(str(c), CELLB if (head and r == 0) or (ci == 0) else CELL) for ci, c in enumerate(row)]
            for r, row in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if head else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
          ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]
    if head:
        st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2f2f5")))
    t.setStyle(TableStyle(st))
    return t


def footer(c, doc):
    c.saveState()
    c.setFont("A", 7.5)
    c.setFillColor(MUTE)
    c.drawString(18 * mm, 10 * mm, "Nifty Options Desk · Rule Set 1 · 12 Dec 2026 · rules only, not investment advice")
    c.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    c.restoreState()


def build(out):
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=18 * mm, title="Rule Set 1 – Trade flow", author="Nifty Options Desk")
    s = []
    s += [Paragraph("Rule Set 1 — how a trade is taken", H1),
          Paragraph("NIFTY desk · saved 12 Dec 2026 · config/rulesets/set1.yaml · one trade at a time, 1 lot, "
                    "entries 09:35–14:30, everything closed by 15:00", SUB),
          Paragraph("Every closed 5-minute candle goes through the steps below in order. A trade is taken only when "
                    "<b>every</b> amber check says yes; any 'no' skips that candle and the desk checks again on the next one.", P),
          Spacer(1, 4), flow(),
          Paragraph("Colours: blue = start, amber = check that can block the trade, green = action, red = exit.", SM),
          PageBreak()]

    s.append(Paragraph("Step 2 — the setup: VWAP trend", H2))
    s.append(Paragraph("All seven conditions must be true on the closed candle (PUT is the exact mirror).", P))
    s.append(table([
        ["Condition", "CALL (buy CE)", "PUT (buy PE)"],
        ["NIFTY futures vs VWAP (5-min)", "futures close above VWAP", "futures close below VWAP"],
        ["EMA stack (5-min)", "EMA 9 > EMA 15 > EMA 20", "EMA 9 < EMA 15 < EMA 20"],
        ["Supertrend 5-min (10, 3)", "up", "down"],
        ["Supertrend 15-min (10, 3)", "up", "down"],
        ["Pullback reclaim", "previous candle dipped to EMA 9 (low ≤ EMA 9 + 2), this candle is green and closes above the previous high",
         "previous candle rose to EMA 9 (high ≥ EMA 9 − 2), this candle is red and closes below the previous low"],
        ["Weekly CPR (step 3)", "close above the weekly CPR top (TC)", "close below the weekly CPR bottom (BC)"],
        ["Time", "09:35 – 14:30", "09:35 – 14:30"],
    ], [45 * mm, 63 * mm, 66 * mm]))
    s.append(Paragraph("CPR = central pivot range from the previous week's high / low / close: pivot = (H+L+C)/3, "
                       "BC = (H+L)/2, TC = 2 × pivot − BC. Weekly, monthly and yearly CPR are drawn on the charts; only "
                       "the weekly one is a filter.", SM))

    s.append(Paragraph("Step 4 — the market score (17 factors)", H2))
    s.append(Paragraph("Each factor votes +1 (CALL), −1 (PUT) or 0. Score = 100 × weighted votes ÷ total weight of the "
                       "factors that have data (−100 … +100). A factor without data is left out, never guessed.", P))
    s.append(table([
        ["Factor", "Weight", "Votes CALL (+1) when …", "Votes PUT (−1) when …"],
        ["EMA 9 / 20", "1.0", "EMA 9 above EMA 20", "EMA 9 below EMA 20"],
        ["20 EMA", "1.0", "close above it and it rose over 3 candles", "close below it and it fell over 3 candles"],
        ["Opening range 9:15–9:30", "1.0", "close above OR high", "close below OR low"],
        ["VWAP (futures)", "1.0", "futures above VWAP", "futures below VWAP"],
        ["Supertrend 5-min", "1.25", "up", "down"],
        ["Daily CPR", "0.75", "close above TC", "close below BC"],
        ["15-min trend", "1.0", "15-min close > EMA 20 and Supertrend up", "15-min close < EMA 20 and Supertrend down"],
        ["Previous day range", "0.5", "close above previous day high", "close below previous day low"],
        ["RSI 14", "0.75", "≥ 55", "≤ 45"],
        ["MACD histogram", "0.75", "> 0", "< 0"],
        ["ADX / DI", "0.75", "ADX ≥ 20 and +DI > −DI", "ADX ≥ 20 and −DI > +DI"],
        ["Volume (futures)", "0.5", "≥ 1.2 × average on a green candle", "≥ 1.2 × average on a red candle"],
        ["Futures OI build-up (30 min)", "1.0 / 0.6", "long build-up; short covering (0.6)", "short build-up; long unwinding (0.6)"],
        ["India VIX", "0.75", "VIX falling while NIFTY is above the day open", "VIX rising while NIFTY is below the day open"],
        ["PCR (OI)", "0.75", "≥ 1.2", "≤ 0.8"],
        ["OI added near ATM", "1.0", "put OI added > 1.3 × call OI added", "call OI added > 1.3 × put OI added"],
        ["OI walls", "0.5", "room to the call wall > 1.5 × room to the put wall", "the opposite"],
    ], [42 * mm, 15 * mm, 58 * mm, 59 * mm]))
    s.append(Spacer(1, 4))
    s.append(KeepTogether([Paragraph("<b>The gate passes only if all four are true:</b>", P), table([
        ["Check", "Rule"],
        ["Score", "at least 70 toward the setup's side (+70 for CALL, −70 for PUT)"],
        ["Supertrend 5-min", "points the same way as the trade"],
        ["Factors against", "at most 1 factor votes against the trade"],
        ["Previous candle", "its technical score was at least 27.5 toward the trade"],
    ], [42 * mm, 132 * mm])]))
    s.append(Paragraph("PCR, OI added, OI walls and India VIX come from the live option chain; backtests have no history "
                       "for them, so there they are left out.", SM))

    s.append(Paragraph("Step 5 — Fibonacci check on NIFTY", H2))
    s.append(table([
        ["Item", "CALL", "PUT"],
        ["The leg", "highest high of the last 36 five-min candles (3 h) before this candle, and the lowest low before that high",
         "lowest low of the last 36 candles, and the highest high before it"],
        ["Leg size", "at least 30 NIFTY points", "at least 30 NIFTY points"],
        ["Pullback depth", "price pulled back 23.6 % – 100 % of the up-leg (did not break its start)",
         "price bounced 23.6 % – 100 % of the down-leg"],
        ["Trigger", "this candle closes back above the 38.2 % retracement level", "closes back below the 38.2 % level"],
    ], [30 * mm, 72 * mm, 72 * mm]))
    s.append(Paragraph("Fibonacci levels (23.6, 38.2, 50, 61.8, 78.6 %) and extensions (127.2 %, 161.8 %) are also drawn "
                       "on the 5-min and 15-min charts and used as targets.", SM))

    s.append(Paragraph("Step 6 — strike pick by Greeks", H2))
    s.append(table([
        ["Rule", "Value"],
        ["Allowed strikes", "|delta| between 0.35 and 0.70 (OTM allowed), premium at most ₹250"],
        ["Ranking", "35 % closeness to delta 0.55 · 20 % low theta burn (% of premium lost per day) · 20 % liquidity "
                    "(volume + OI) · 15 % gamma per rupee · 10 % bid/ask spread (neutral when Groww gives none)"],
        ["Chosen", "the highest-ranked strike"],
    ], [42 * mm, 132 * mm]))

    s.append(Paragraph("Step 7 — Fibonacci check on the premium", H2))
    s.append(Paragraph("The same up-leg / pullback / 38.2 % test is run on the chosen option's own 5-minute candles "
                       "(leg at least 10 option points). If the premium has no clear swing the check is 'n/a' and does not "
                       "block. Premium Fibonacci extensions are added to the target levels.", P))

    s.append(KeepTogether([Paragraph("Step 8 — stop and target", H2), table([
        ["Item", "Rule"],
        ["Stop", "−25 option points from the entry premium. Fixed: it never moves."],
        ["Chart levels", "daily / weekly / monthly / yearly CPR, previous day high / low, opening range, day range "
                         "(9:15–9:35), OI walls, Fibonacci retracements and extensions — converted into option points with "
                         "the strike's delta and gamma (premium change ≈ delta × move + ½ × gamma × move²)"],
        ["T1 / T2", "the first and second chart level beyond the entry (at least +5 option points away, trimmed 3 points "
                    "before the level)"],
        ["Trend day with the trade", "(day's net move ≥ 35 % of its range) → target = T1 if it is beyond +30, else +30"],
        ["Other days", "+30, or T1 if it is closer"],
        ["Limits", "never below +20, never above +60"],
    ], [42 * mm, 132 * mm])]))

    s.append(Paragraph("Step 9 — entry", H2))
    s.append(Paragraph("BUY 1 lot of the chosen contract. In Paper mode the desk records it. Only when the user has switched "
                       "<b>Live ON</b> on the /live page (static IP registered, segment and balance checks passed) does the desk "
                       "also send a real market order to Groww, followed by an OCO order holding the target and stop.", P))

    s.append(Paragraph("Step 10 — managing the open trade", H2))
    s.append(table([
        ["Rule", "What happens"],
        ["Day turns trendy with the trade", "target moves out to T1"],
        ["Half way to T1", "target moves out to T2"],
        ["Targets only move out", "the target is never lowered, the stop never moves (so the broker OCO can follow it)"],
        ["Early exit", "after 15 minutes, if the 5-min and 15-min premium pulse are not with the trade, the current "
                       "hour's trend is not with it, and the premium never got above +10 → exit at market"],
    ], [52 * mm, 122 * mm]))

    s.append(Paragraph("Step 11 — exit and limits", H2))
    s.append(table([
        ["Rule", "Value"],
        ["Exits", "target hit · stop hit · early exit · 15:00 square-off (hard)"],
        ["Open trades", "only one at a time; the next is looked for once it has closed"],
        ["Day limits", "none: no ₹ day stop, no trade count limit, no cool-down"],
        ["After 14:30", "no new counted entries; 14:31–15:20 signals are only watched (not counted), closed by 15:29"],
        ["Stop trading", "the header's Stop button blocks every new signal and switches Live off; open trades still run "
                         "to their exit"],
    ], [42 * mm, 132 * mm]))

    s.append(Paragraph("Backtest of Set 1", H2))
    s.append(table([
        ["Period", "Trades", "Target / stop / 15:00", "Net per lot", "Worst losing run"],
        ["50 Groww trading days, 1 Oct – 11 Dec 2026", "36", "15 / 11 / 10", "≈ +₹34,000", "−₹11,800"],
    ], [62 * mm, 17 * mm, 35 * mm, 28 * mm, 32 * mm]))
    s.append(Paragraph("Before brokerage and taxes. Option premiums are Black-Scholes estimates (IV 14 %); the option chain, "
                       "India VIX and the premium Fibonacci check have no history, so live trading will differ. Results were "
                       "uneven over time: target hits by thirds of the period were 4 of 13, 3 of 10 and 8 of 13. "
                       "Past results do not promise future ones.", SM))
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build(sys.argv[1])
