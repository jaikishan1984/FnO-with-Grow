"""S05 6-month study, step 5: write the workbook (same layout as the reference docs/NIFTY_rule_combinations_6m.xlsx).
Needs openpyxl (not in the desk's venv): run with any Python that has it, e.g.
    <python-with-openpyxl> research/s05/xlsx.py data/research/s05/book.pkl docs/NIFTY_S05_combinations_Jun-Dec.xlsx
"""
import pickle, re, sys
from datetime import date
from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L
from openpyxl.worksheet.hyperlink import Hyperlink


def link(cell, sheet):
    """In-workbook link to a sheet's A1 (location link, not an external address)."""
    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{sheet}'!A1")
    cell.font = LINK

B = pickle.load(open(sys.argv[1], "rb"))
OUT = sys.argv[2]
DAYS, SHORT, LOT = B["days"], B["short"], B["lot"]
ND = len(DAYS)
HALF2 = date(2026, 10, 1)
LAST30 = DAYS[-30]
MONTHS = [("Jun", 6), ("Jul", 7), ("Aug", 8), ("Sep", 9), ("Oct", 10), ("Nov", 11), ("Dec", 12)]

H = Font(bold=True, color="FFFFFF"); HF = PatternFill("solid", fgColor="1F3864")
T = Font(bold=True, size=14); SUB = Font(italic=True, color="555555"); BOLD = Font(bold=True)
PICKF = PatternFill("solid", fgColor="E2EFDA"); RECF = PatternFill("solid", fgColor="C6EFCE")
LINK = Font(color="0563C1", underline="single")
GREEN = PatternFill("solid", fgColor="C6EFCE"); RED = PatternFill("solid", fgColor="FFC7CE")
INR, PCT, DT = '#,##0;[Red]-#,##0', '0%', 'yyyy-mm-dd'

wb = Workbook()
ws_sum = wb.active; ws_sum.title = "Summary"
ws_mon = wb.create_sheet("Month by month")
ws_imp = wb.create_sheet("Rule impact")
ws_top = wb.create_sheet("Top 2000")
ws_dh = wb.create_sheet("Daily target hits")
ws_dn = wb.create_sheet("Daily net")
ws_not = wb.create_sheet("Notes")


def header(ws, row, names, widths=None):
    for k, n in enumerate(names, 1):
        c = ws.cell(row, k, n); c.font = H; c.fill = HF; c.alignment = Alignment(wrap_text=True, vertical="center")
    if widths:
        for k, w in enumerate(widths, 1):
            ws.column_dimensions[L(k)].width = w


def posneg(ws, rng):
    ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
    ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=RED))


def sheet_title(s):
    per = "1aday" if s["first"] else "all"
    nm = f"{s['id']} {'+'.join(s['fams'])} · {','.join(s['filts']) or 'none'} · {per} · {s['pack_name']}"
    return re.sub(r"[:\\/?*\[\]]", "", nm)[:31]


# ── Notes (inputs other sheets refer to) ──
I = B["info"]
ws_not["A1"] = "Notes, inputs and how to read this workbook"; ws_not["A1"].font = T
header(ws_not, 3, ["Input", "Value", "Source / meaning"], [34, 16, 120])
for r, (a, b, c) in enumerate([
        ("Lot size (NIFTY)", LOT, "Groww instrument list, Dec 2026 (1 lot = 65)"),
        ("First test day", DAYS[0], "1 Jun 2026 (May candles used only to warm up indicators, average range and room)"),
        ("Last test day", DAYS[-1], "last Groww session before the run"),
        ("Second half starts", HALF2, "Jun–Sep = first half, Oct–Dec = second half"),
        ("Last-30-days window starts", LAST30, "last 30 trading days")], 4):
    ws_not.cell(r, 1, a); ws_not.cell(r, 2, b); ws_not.cell(r, 3, c)
    if isinstance(b, date):
        ws_not.cell(r, 2).number_format = DT
notes = [
    ("WHAT WAS TESTED", True),
    (f"Every combination of the CURRENT desk rules (rule set S05, config/rules.yaml on 13 Dec 2026): 6 setup families (each on/off) × "
     f"5 filters (each on/off) × trades per day (all / first only) × 48 exit settings = {I['combos']:,} combinations on {ND} NIFTY trading days "
     f"(1 Jun – 11 Dec 2026). Many give exactly the same trades: merged into {I['distinct']:,} distinct results (the version with the fewest rules "
     f"is kept; 'Same as' says how many combinations it stands for). {I['profitable']:,} combinations made money; {I['steady']:,} made money in all 7 months "
     f"and in both halves.", False),
    ("Setup families: P3 = P3 calm pullback · SRR = support bounce / resistance reject · SRB = resistance breakout / support breakdown · "
     "A = trend pullback · B = opening-range breakout · SC = sheet confluence (R1-R3). Conditions exactly as in rules.yaml.", False),
    ("Filters: RM room ≥ 100 NIFTY pts in the trade's direction (ON in the desk today) · PA entry candle closes in the top 30 % of its range "
     "(bottom for PUT) and the last 3 one-minute candles moved with the trade (desk: shown, not blocking) · CH choppy day: if 9:15–10:30 kept "
     "< 35 % of its range, no trades after 10:30 (desk: shown, off) · DB only the 9:30 day-bias side when it has one (desk: shown, off) · "
     "AM morning only, entries until 12:15.", False),
    ("Exit settings (all in OPTION points, like ⚙ Settings): stop 15 / 20 / 25 / 30 × fixed target 20 / 25 / 30 / 40 × target mode: "
     "'fixed' = the fixed target every day · 'chart' = on a TREND DAY with the trade (9:15 → signal net ≥ 35 % of the day's range) the first "
     "level on the option's own 5-min chart (swing high / today's high / previous session high) between the fixed target and +60, else the "
     "fixed target (the desk today) · 'chart+trail10' = chart + the trailing stop 10 pts (no-loss after +10, then 10 under the high, 5 after "
     "the first chart level; trend-day trades only). Desk today = SL25 T25 chart.", False),
    ("Names read: setup families | filters | trades per day | exit settings. Example 'P3+SRB+A+B+SC | RM,CH,AM | all | SL30 T20 fixed'.", False),
    ("HOW TRADES WERE SIMULATED", True),
    (f"The desk's own rule engine (app/rules.py) on closed 5-min Groww candles, entries 09:35–14:30, the first passing setup in rules.yaml "
     f"order, ONE trade at a time (the next can start on the candle in which the previous one closed), square-off 15:00 (close of the 14:55 "
     f"candle); a candle touching both stop and target = stop. Check: the unmodified rules.yaml fires on exactly the same 1,472 setup "
     f"candles as this study's 'RM' hits, and the fast replay matched a plain replay on 26 random combinations.", False),
    (f"Strike: the desk's S05 pick, |delta| nearest 0.55 inside 0.35–0.70 and premium ≤ ₹250, nearest weekly expiry (Tuesday). Option prices: "
     f"Black-Scholes on every 5-min NIFTY candle (option high/low from the candle's high/low) with that day's implied volatility, read from "
     f"Groww's REAL December-2026 monthly option prices ({I['iv_min']:.1%}–{I['iv_max']:.1%}). Checked on real weekly contracts (2–11 Dec, "
     f"7,327 five-min closes): premium LEVEL off by 14 % on average, but premium MOVES over 30 / 60 min within 5 / 7 pts of the real move, "
     f"same direction in 100 % of moves ≥ 15 pts, estimates ≈ 10 % smaller than real (so targets here are, if anything, a little harder). "
     f"Charges per trade (brokerage, STT, exchange, SEBI, IPFT, stamp, GST) from config/charges.yaml are in 'Net ₹'. 1 lot per trade.", False),
    ("NIFTY futures exist in Groww only from 30 Sep (expired contracts are not served). Before that the futures-VWAP condition of setups A and B "
     "uses the index's own session average; futures volume is optional (never blocks).", False),
    ("Not testable (Groww keeps no history): option chain (PCR, OI walls, OI side), India VIX, premium pulse. Expiry-day options can be very cheap: "
     "a 25-pt stop under a ₹10 premium cannot be hit, as on the desk. Live trading will differ (slippage, real weekly IV, fills).", False),
    ("HOW TO PICK", True),
    (f"With {I['combos']:,} combinations some will look great by luck. Prefer results that hold in every month and in BOTH halves. "
     f"The RECOMMENDED row was chosen by a fixed rule applied to Jun–Sep ONLY; Oct–Dec was not looked at. All {I['wf_n']} combinations that "
     f"passed that rule on Jun–Sep also made money on Oct–Dec ({I['wf_pos']}/{I['wf_n']}, median ₹{I['wf_median']:,}). Stop 30 / target 20 "
     f"needs more than 60 % targets just to break even: watch the target-hit % live. Past results do not promise future ones; this is not "
     f"investment advice.", False)]
r = 11
for txt, bold in notes:
    c = ws_not.cell(r, 1, txt); c.alignment = Alignment(wrap_text=True, vertical="top")
    if bold:
        c.font = BOLD
    else:
        ws_not.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        ws_not.row_dimensions[r].height = max(30, 15 * (len(txt) // 150 + 1))
    r += 1

# ── one sheet per shortlisted combination ──
ROW0 = 6                       # first day row
ROWN = ROW0 + ND - 1           # last day row
S0 = ROWN + 2                  # stats block
STATS = ["Total", "Target-hit %", "Max drawdown ₹", "Days traded", "Days with a target hit", "Profitable days", "Losing days",
         "Most target hits in a day", "Day with most target hits", "Charges ₹", "Jun–Sep net ₹", "Oct–Dec net ₹",
         "Last 30 days net ₹", "Months in profit (of 7)"] + [f"{m} net ₹" for m, _ in MONTHS] + ["Worst month ₹", "Wins (net > 0)", "Win % (net > 0)"]
SR = {s: S0 + k for k, s in enumerate(STATS)}
TH = SR["Win % (net > 0)"] + 3   # trade header row
TCOLS = ["#", "Date", "Entry", "Exit", "Setup", "Side", "Contract", "Expiry", "NIFTY at entry", "NIFTY at exit", "Entry premium ₹",
         "Exit premium ₹", "Delta", "Target (option pts)", "Stop (option pts)", "Target type", "Result", "Option pts", "Gross ₹",
         "Charges ₹", "Net ₹", "Running ₹", "Peak ₹", "Drawdown ₹", "IV", "Why this target", "RM ok?", "PA ok?", "CH ok?", "DB ok?",
         "AM ok?", "Room (NIFTY pts)", "9:30 bias"]
names = {}
for s in SHORT:
    ws = wb.create_sheet(sheet_title(s)); names[s["id"]] = ws.title
    st = s["stats"]
    ws["A1"] = f"{s['id']} · {s['name']}"; ws["A1"].font = T
    ws["A2"] = ("Setups: " + ", ".join(B["fam_name"][f] for f in s["fams"]) + " · Filters: "
                + (", ".join(B["filt_name"][f] for f in s["filts"]) or "none") + " · "
                + ("first signal of the day only" if s["first"] else "every signal (one at a time)") + f" · Exits: {s['pack_name']}"
                + (f" · stands for {s['same_as']} equal combinations" if s["same_as"] > 1 else "") + (f" · PICK: {s['pick']}" if s["pick"] else ""))
    ws["A2"].font = SUB
    ws["A3"] = "← Summary"; link(ws["A3"], "Summary")
    header(ws, 5, ["Date", "Day", "Trades", "Target hits", "Stops", "15:00 exits", "Net ₹", "Running total ₹", "Trailing exits"])
    tr = s["trades"]; t0, t1 = TH + 1, TH + len(tr)
    rB, rQ, rU = f"$B${t0}:$B${t1}", f"$Q${t0}:$Q${t1}", f"$U${t0}:$U${t1}"
    for k, d in enumerate(DAYS):
        r = ROW0 + k
        ws.cell(r, 1, d).number_format = DT
        ws.cell(r, 2, f'=TEXT(A{r},"ddd")')
        ws.cell(r, 3, f"=COUNTIFS({rB},A{r})")
        ws.cell(r, 4, f'=COUNTIFS({rB},A{r},{rQ},"target")')
        ws.cell(r, 5, f'=COUNTIFS({rB},A{r},{rQ},"stop")')
        ws.cell(r, 6, f'=COUNTIFS({rB},A{r},{rQ},"15:00")')
        ws.cell(r, 7, f"=SUMIFS({rU},{rB},A{r})").number_format = INR
        ws.cell(r, 8, f"=G{r}" if k == 0 else f"=H{r - 1}+G{r}").number_format = INR
        ws.cell(r, 9, f'=COUNTIFS({rB},A{r},{rQ},"trail")')
    posneg(ws, f"G{ROW0}:G{ROWN}")
    dr = lambda c: f"{c}{ROW0}:{c}{ROWN}"
    f = {
        "Total": None,
        "Target-hit %": f"=IF(C{SR['Total']}>0,D{SR['Total']}/C{SR['Total']},0)",
        "Max drawdown ₹": f"=MIN(0,MIN($X${t0}:$X${t1}))",
        "Days traded": f'=COUNTIF({dr("C")},">0")',
        "Days with a target hit": f'=COUNTIF({dr("D")},">0")',
        "Profitable days": f'=COUNTIF({dr("G")},">0")',
        "Losing days": f'=COUNTIF({dr("G")},"<0")',
        "Most target hits in a day": f"=MAX({dr('D')})",
        "Day with most target hits": f'=IF(MAX({dr("D")})=0,"-",INDEX({dr("A")},MATCH(MAX({dr("D")}),{dr("D")},0)))',
        "Charges ₹": f"=SUM($T${t0}:$T${t1})",
        "Jun–Sep net ₹": f'=SUMIFS({dr("G")},{dr("A")},"<"&Notes!$B$7)',
        "Oct–Dec net ₹": f'=SUMIFS({dr("G")},{dr("A")},">="&Notes!$B$7)',
        "Last 30 days net ₹": f'=SUMIFS({dr("G")},{dr("A")},">="&Notes!$B$8)',
        "Months in profit (of 7)": f'=COUNTIF(C{SR["Jun net ₹"]}:C{SR["Dec net ₹"]},">0")',
        "Worst month ₹": f"=MIN(C{SR['Jun net ₹']}:C{SR['Dec net ₹']})",
        "Wins (net > 0)": f'=COUNTIF($U${t0}:$U${t1},">0")',
        "Win % (net > 0)": f"=IF(C{SR['Total']}>0,C{SR['Wins (net > 0)']}/C{SR['Total']},0)",
    }
    for m, mo in MONTHS:
        nxt = "DATE(2027,1,1)" if mo == 12 else f"DATE(2026,{mo + 1},1)"
        f[f"{m} net ₹"] = f'=SUMIFS({dr("G")},{dr("A")},">="&DATE(2026,{mo},1),{dr("A")},"<"&{nxt})'
    for lbl, row in SR.items():
        ws.cell(row, 1, lbl).font = BOLD
        if lbl == "Total":
            for col in "CDEFGI":
                ws[f"{col}{row}"] = f"=SUM({dr(col)})"
            ws[f"G{row}"].number_format = INR
        else:
            c = ws.cell(row, 3, f[lbl])
            c.number_format = PCT if "%" in lbl else DT if lbl == "Day with most target hits" else INR if "₹" in lbl else "0"
    ws.cell(TH - 1, 1, "Every trade").font = BOLD
    header(ws, TH, TCOLS)
    for k, t in enumerate(tr):
        r = t0 + k
        vals = [k + 1, t["date"], t["entry"], t["exit"], t["setup"], t["side"], t["contract"], t["expiry"], t["spot"], t["exit_spot"],
                t["entry_prem"], t["exit_prem"], t["delta"], t["target_pts"], t["sl_pts"], t["kind"], t["result"], t["pts"],
                f"=R{r}*Notes!$B$4", t["charges"], f"=S{r}-T{r}", f"=U{r}" if k == 0 else f"=V{r - 1}+U{r}",
                f"=MAX(0,V{r})" if k == 0 else f"=MAX(W{r - 1},V{r})", f"=V{r}-W{r}", t["iv"], t["why"],
                *("yes" if t[x] else "no" for x in ("RM", "PA", "CH", "DB", "AM")), t["room"], t["bias"]]
        for c, v in enumerate(vals, 1):
            ws.cell(r, c, v)
        ws.cell(r, 2).number_format = DT
        for c in (19, 21, 22, 23, 24):
            ws.cell(r, c).number_format = INR
        ws.cell(r, 25).number_format = "0.0%"
    posneg(ws, f"U{t0}:U{t1}")
    for k, w in enumerate([12, 6, 8, 8, 18, 6, 17, 11, 10, 10, 10, 10, 7, 10, 9, 9, 8, 9, 10, 9, 10, 11, 10, 11, 7, 70, 6, 6, 6, 6, 6, 9, 8], 1):
        ws.column_dimensions[L(k)].width = w
    ws.freeze_panes = "A6"

# ── Summary ──
ws = ws_sum
ws["A1"] = f"NIFTY: every combination of the desk's current rules (S05), {DAYS[0]:%d %b} – {DAYS[-1]:%d %b %Y} ({ND} trading days, Groww data)"
ws["A1"].font = T
ws["A2"] = (f"{I['combos']:,} combinations tested ({I['distinct']:,} distinct results). 1 lot, after charges, estimated option prices. "
            "Read 'Notes' first. Click an ID to open its day-by-day sheet with every trade.")
ws["A2"].font = SUB
ws["A4"] = "Picks (formulas over the shortlist below)"; ws["A4"].font = BOLD
PH = ["Pick", "ID", "Combination", "Trades", "Target hits", "Target-hit %", "Net ₹", "Max drawdown ₹", "Months in profit",
      "Jun–Sep ₹", "Oct–Dec ₹", "Worst month ₹", "Why it is listed"]
header(ws, 5, PH)
SH0 = 5 + len(B["picks"]) + 4  # shortlist header row
SHH = ["ID", "Combination", "Setups", "Filters", "Per day", "Exits", "Trades", "Target hits", "Stops", "Trailing exits", "15:00 exits",
       "Target-hit %", "Net ₹", "Avg net ₹ / trade", "Max drawdown ₹", "Days with a target hit", "Profitable days",
       "Months in profit (of 7)", "Worst month ₹", "Jun–Sep net ₹", "Oct–Dec net ₹", "Last 30 days ₹", "Win % (net > 0)",
       "Most target hits in a day", "Day with most target hits", "Same as (combos)", "Pick"]
ws.cell(SH0 - 1, 1, "Shortlist: every pick, plus the leaders on net ÷ drawdown, steady profit, target-hit %, profit and the "
        "Jun–Sep-only rule").font = BOLD
header(ws, SH0, SHH, [11, 46, 22, 14, 8, 20, 8, 8, 7, 8, 8, 9, 10, 9, 11, 9, 9, 9, 10, 11, 11, 10, 9, 9, 12, 8, 46])
row_of = {}
for k, s in enumerate(SHORT):
    r = SH0 + 1 + k; row_of[s["id"]] = r
    q = f"'{names[s['id']]}'!"
    link(ws.cell(r, 1, s["id"]), names[s["id"]])
    vals = [s["name"], "+".join(s["fams"]), ",".join(s["filts"]) or "none", "first only" if s["first"] else "all", s["pack_name"],
            f"={q}C{SR['Total']}", f"={q}D{SR['Total']}", f"={q}E{SR['Total']}", f"={q}I{SR['Total']}", f"={q}F{SR['Total']}",
            f"={q}C{SR['Target-hit %']}", f"={q}G{SR['Total']}", f"=IF(G{r}>0,M{r}/G{r},0)", f"={q}C{SR['Max drawdown ₹']}",
            f"={q}C{SR['Days with a target hit']}", f"={q}C{SR['Profitable days']}", f"={q}C{SR['Months in profit (of 7)']}",
            f"={q}C{SR['Worst month ₹']}", f"={q}C{SR['Jun–Sep net ₹']}", f"={q}C{SR['Oct–Dec net ₹']}",
            f"={q}C{SR['Last 30 days net ₹']}", f"={q}C{SR['Win % (net > 0)']}", f"={q}C{SR['Most target hits in a day']}",
            f"={q}C{SR['Day with most target hits']}", s["same_as"], s["pick"]]
    for cc, v in enumerate(vals, 2):
        ws.cell(r, cc, v)
    for cc in (13, 14, 15, 19, 20, 21, 22):
        ws.cell(r, cc).number_format = INR
    for cc in (12, 23):
        ws.cell(r, cc).number_format = PCT
    ws.cell(r, 25).number_format = DT
    if s["pick"]:
        for cc in range(1, len(SHH) + 1):
            ws.cell(r, cc).fill = PICKF
posneg(ws, f"M{SH0 + 1}:M{SH0 + len(SHORT)}"); posneg(ws, f"S{SH0 + 1}:V{SH0 + len(SHORT)}")
for k, (lbl, sid, why) in enumerate(B["picks"]):
    r = 6 + k; sr = row_of[sid]
    vals = [lbl, f"=A{sr}", f"=B{sr}", f"=G{sr}", f"=H{sr}", f"=L{sr}", f"=M{sr}", f"=O{sr}", f"=R{sr}", f"=T{sr}", f"=U{sr}", f"=S{sr}", why]
    for cc, v in enumerate(vals, 1):
        c = ws.cell(r, cc, v)
        if k == 0:
            c.fill = RECF; c.font = BOLD
    link(ws.cell(r, 2), names[sid])
    if k == 0:
        ws.cell(r, 2).font = Font(bold=True, color="0563C1", underline="single")
    for cc in (7, 8, 10, 11, 12):
        ws.cell(r, cc).number_format = INR
    ws.cell(r, 6).number_format = PCT
posneg(ws, f"G6:G{5 + len(B['picks'])}"); posneg(ws, f"J6:L{5 + len(B['picks'])}")
ws.column_dimensions["A"].width = 46
ws.freeze_panes = "A6"

# ── Month by month ──
ws = ws_mon
ws["A1"] = "Month by month: net ₹ per lot after charges (Jun–Dec 2026; Dec is a part-month)"; ws["A1"].font = T
ws["A2"] = "Formulas linked to each combination's sheet. Green = profit, red = loss."; ws["A2"].font = SUB
header(ws, 4, ["ID", "Combination"] + [m for m, _ in MONTHS] + ["Months in profit", "Worst month ₹", "Pick"],
       [8, 58] + [10] * 7 + [10, 12, 46])
for k, s in enumerate(SHORT):
    r = 5 + k; q = f"'{names[s['id']]}'!"
    link(ws.cell(r, 1, s["id"]), names[s["id"]])
    ws.cell(r, 2, s["name"])
    for j, (m, _) in enumerate(MONTHS):
        ws.cell(r, 3 + j, f"={q}C{SR[f'{m} net ₹']}").number_format = INR
    ws.cell(r, 10, f'=COUNTIF(C{r}:I{r},">0")')
    ws.cell(r, 11, f"=MIN(C{r}:I{r})").number_format = INR
    ws.cell(r, 12, s["pick"])
posneg(ws, f"C5:I{4 + len(SHORT)}"); posneg(ws, f"K5:K{4 + len(SHORT)}")
ws.freeze_panes = "C5"

# ── Rule impact ──
ws = ws_imp
ws["A1"] = "Rule impact over ALL combinations: average result with the rule vs without it"; ws["A1"].font = T
ws["A2"] = (f"Values computed by research/s05/combos.py over all {I['combos']:,} combinations. For the exit rows: with = that value, "
            "without = the other values of the same setting."); ws["A2"].font = SUB
header(ws, 4, ["Rule", "Avg net ₹ with", "Avg net ₹ without", "Difference ₹", "Avg target hits with", "Avg target hits without",
               "Avg target-hit % with", "Avg target-hit % without", "Avg max drawdown ₹ with", "Avg max drawdown ₹ without",
               "Avg trades with", "Avg trades without", "Avg months in profit with", "Avg months in profit without", "Verdict on profit"],
       [46] + [12] * 13 + [20])
for k, row in enumerate(B["impact"]):
    r = 5 + k
    lbl, nw, nwo, tw, two, pw, pwo, dw, dwo, cw, cwo, mw, mwo = row
    vals = [lbl, nw, nwo, f"=B{r}-C{r}", tw, two, pw, pwo, dw, dwo, cw, cwo, mw, mwo,
            f'=IF(D{r}>1000,"Helps (keep)",IF(D{r}<-1000,"Hurts (leave out)","About the same"))']
    for cc, v in enumerate(vals, 1):
        ws.cell(r, cc, v)
    for cc in (2, 3, 4, 9, 10):
        ws.cell(r, cc).number_format = INR
    for cc in (5, 6, 11, 12, 13, 14):
        ws.cell(r, cc).number_format = "0.0"
    for cc in (7, 8):
        ws.cell(r, cc).number_format = "0.0%"
posneg(ws, f"D5:D{4 + len(B['impact'])}")

# ── Top 2000 ──
ws = ws_top
ws["A1"] = "Top 2,000 distinct results by net profit (values from combos.py; use the filter buttons)"; ws["A1"].font = T
ws["A2"] = "Each row may stand for several equal combinations ('Same as'). Shortlisted ones link to their sheet."; ws["A2"].font = SUB
header(ws, 4, ["Rank", "ID (sheet)", "Combination", "Trades", "Target hits", "Target-hit %", "Net ₹", "Max drawdown ₹",
               "Months in profit", "Jun–Sep ₹", "Oct–Dec ₹", "Last 30 days ₹", "Days with a target hit", "Same as"],
       [6, 9, 58, 8, 8, 9, 10, 11, 9, 10, 10, 10, 9, 8])
for k, row in enumerate(B["top"]):
    r = 5 + k
    for cc, v in enumerate(row, 1):
        ws.cell(r, cc, v)
    if row[1]:
        link(ws.cell(r, 2), names[row[1]])
    ws.cell(r, 6).number_format = PCT
    for cc in (7, 8, 10, 11, 12):
        ws.cell(r, cc).number_format = INR
ws.auto_filter.ref = f"A4:N{4 + len(B['top'])}"
ws.freeze_panes = "A5"

# ── Daily target hits / Daily net ──
for ws, col, title in ((ws_dh, "D", "Successful trades (target hits) per day"), (ws_dn, "G", "Net ₹ per day")):
    ws["A1"] = title; ws["A1"].font = T
    ws["A2"] = "Rows = trading days, columns = shortlisted combinations (formulas linked to each sheet)."; ws["A2"].font = SUB
    last = L(3 + len(SHORT))
    for k, s in enumerate(SHORT):
        ws.cell(3, 4 + k, s["name"]).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[3].height = 90
    header(ws, 4, ["Date", "Best that day", "Which combination"] + [s["id"] for s in SHORT], [12, 10, 40] + [9] * len(SHORT))
    for j, d in enumerate(DAYS):
        r = 5 + j
        ws.cell(r, 1, d).number_format = DT
        ws.cell(r, 2, f"=MAX($D{r}:${last}{r})")
        ws.cell(r, 3, f"=INDEX($D$3:${last}$3,MATCH(B{r},$D{r}:${last}{r},0))")
        for k, s in enumerate(SHORT):
            c = ws.cell(r, 4 + k, f"='{names[s['id']]}'!{col}{ROW0 + j}")
            if col == "G":
                c.number_format = INR
        if col == "G":
            ws.cell(r, 2).number_format = INR
    if col == "G":
        posneg(ws, f"D5:{last}{4 + ND}")
    ws.freeze_panes = "D5"

wb.save(OUT)
print("saved", OUT, "sheets", len(wb.sheetnames))
