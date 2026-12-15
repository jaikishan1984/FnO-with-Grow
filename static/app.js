const IST = 19800;
const $ = (id) => document.getElementById(id);
const fmt = (n, d = 2) => (n == null || isNaN(n) ? "—" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
const inr = (n, sign) => (n == null ? "—" : (sign && n > 0 ? "+" : "") + (n < 0 ? "−" : "") + "₹" + Math.abs(Number(n)).toLocaleString("en-IN", { maximumFractionDigits: 0 }));
const lakh = (n) => (n == null ? "—" : (n / 1e5).toFixed(1) + "L");
const tIST = (s) => new Date((s + IST) * 1000).toISOString().slice(11, 16);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
function setHTML(id, html) { const el = $(id); if (el._h !== html) { el._h = html; el.innerHTML = html; } }
let S = null, lastTone = null;

// ── sound cue on new signal / exit ──
function beep(freq) {
  try { const a = new AudioContext(), o = a.createOscillator(), g = a.createGain(); o.frequency.value = freq; o.connect(g); g.connect(a.destination);
    g.gain.value = 0.08; o.start(); o.stop(a.currentTime + 0.35); } catch {}
}

// ── charts ──
function makeChart(el) {
  const chart = LightweightCharts.createChart(el, {
    autoSize: true, layout: { background: { color: "#1c1c1e" }, textColor: "#98989f" },
    grid: { vertLines: { color: "#2c2c2e" }, horzLines: { color: "#2c2c2e" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#262d36" }, rightPriceScale: { borderColor: "#262d36" }, crosshair: { mode: 0 },
  });
  const line = (color, w) => chart.addLineSeries({ color, lineWidth: w, priceLineVisible: false, lastValueVisible: false });
  return { chart, candles: chart.addCandlestickSeries({ upColor: "#30d158", downColor: "#ff453a", borderVisible: false, wickUpColor: "#30d158", wickDownColor: "#ff453a" }),
    e9: line("#5b9dff", 1), e15: line("#b07cff", 1), e20: line("#e0a030", 2) };
}
const charts = { "5m": makeChart($("c5")), "15m": makeChart($("c15")) };
async function loadCandles(tf) {
  let r; try { r = await fetch(`/api/candles?tf=${tf}`); } catch { return; }
  if (!r.ok) return;
  const d = await r.json(), c = charts[tf];
  c.candles.setData(d.candles.map((b) => ({ time: b.t + IST, open: b.o, high: b.h, low: b.l, close: b.c })));
  const ln = (arr) => d.candles.map((b, i) => (arr[i] == null ? null : { time: b.t + IST, value: arr[i] })).filter(Boolean);
  c.e9.setData(ln(d.ema9)); c.e15.setData(ln(d.ema15)); c.e20.setData(ln(d.ema20));
  if (tf === "5m" && S) {
    // user, 2026-12-10: mark only the trades actually taken (same list as the counts above), not blocked signals
    // (e.g. a signal while another trade was still open). Watched-after-14:30 trades are marked faintly.
    const pos = (S.positions || []).filter((p) => p.entry_bar);
    c.candles.setMarkers(pos.map((p) => ({ time: p.entry_bar + IST, position: p.side === "CE" ? "belowBar" : "aboveBar",
      color: p.observed ? "#bf5af2" : p.side === "CE" ? "#26a69a" : "#ef5350", shape: p.side === "CE" ? "arrowUp" : "arrowDown",
      text: (p.side === "CE" ? "CALL" : "PUT") + (p.observed ? " (watched)" : "") })).sort((a, b) => a.time - b.time));
  }
  $("src15").textContent = d.feed === "dryrun" ? "practice data" : `${BRK()} live`;
}

// ── the big "what to do now" box ──
function renderScalp() {
  // Opening scalp card (user, 2026-12-15): WATCH ONLY: shown + paper-tracked, never counted, no live order, no pop-up
  const b = S.scalp; $("scalpbox").style.display = b ? "" : "none"; if (!b) return;
  const side = (s) => s === "CE" ? "🟢 CALL" : "🔴 PUT";
  const trades = (b.trades || []).map((x) => {
    const res = x.status === "open" ? `open · now ₹${(+x.ltp || 0).toFixed(2)}`
      : `${esc(x.reason || "closed")} at ₹${(+x.sell || 0).toFixed(2)} (${esc(x.sell_time || "")}) · ${(x.pts >= 0 ? "+" : "") + (+x.pts || 0).toFixed(1)} option pts · ₹${Math.round(x.inr || 0).toLocaleString("en-IN")}`;
    return `<div class="tr"><b>${side(x.side)} · ${esc(x.contract)}</b> · bought ${esc(x.buy_time)} at ₹${(+x.buy || 0).toFixed(2)}`
      + (x.sl ? ` · stop ₹${(+x.sl).toFixed(2)} · target ₹${(+x.target).toFixed(2)}` : "") + `<br>${res}`
      + (x.src === "replay" ? `<br><span class="faint">From today's replay: the desk wasn't running these rules yet at that candle.</span>` : "") + `</div>`;
  }).join("");
  const none = b.phase === "before" ? `Checks start with the 9:25 candle (entry at 9:30).` : b.phase === "open" ? `No opening scalp yet today.` : `No opening scalp today.`;
  const chk = b.phase === "open" ? (b.now || []).map((n) => `<div class="chk">${side(n.side)}: <b>${n.passed}/${n.total}</b> checks met</div>`
      + (n.missing.length && n.passed >= n.total - 2 ? `<div class="miss">missing: ${n.missing.map(esc).join(" · ")}</div>` : "")).join("") : "";
  setHTML("scalpbox", `<h2>⚡ Opening scalp${b.watch_only ? " · watch only" : ""}</h2><div class="sub">9:15 + 9:20 candles watched · entries ${esc(b.window)} · 9:15 candle sets the side, a strong candle breaks the previous one · ATM · stop ${b.sl} / target ${b.target} option pts (1:2) · ${b.per_day ? `up to ${b.per_day} a day` : "no daily limit"}, one trade open at a time (shared with S05) · ${b.watch_only ? "not counted, no live order" : "counted like every trade: paper, live order when Live is ON, pop-up"}</div>`
    + (trades || `<div class="chk faint">${none}</div>`) + chk);
}

function renderAction() {
  $("gapnote").style.display = S.gap_note ? "" : "none";
  if (S.gap_note) setHTML("gapnote", "😴 " + esc(S.gap_note));
  renderPulse();
  renderTiles();
  renderDayVerdict();
  const g = S.guide;
  let btns = "";
  if (g.tone === "signal") {
    btns = g.tracking
      ? `<div class="btns"><button class="go" onclick="approve('${g.signal_id}')">✓ I took this trade — track it</button><button onclick="reject('${g.signal_id}')">Skip this signal</button></div>`
      : `<div class="btns"><button onclick="reject('${g.signal_id}')">Skip this signal</button></div>
         <div class="warn">Tracking is off. To have the desk track trades you take, set <b>mode: paper</b> in config/guardrails.yaml.</div>`;
  }
  const warns = (g.warnings || []).concat(S.candle_note ? [S.candle_note] : []).map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("");
  const r = S.report;
  const nt = g.report && r && r.not_taken.length
    ? `<details style="margin-top:10px"><summary>Setups the desk did not trade (${r.not_taken.length})</summary>${r.not_taken.map((x) => `<div class="line mute">${esc(x.time)} ${x.side === "CE" ? "CALL" : "PUT"}: ${esc(x.status)}: ${esc(x.why)}</div>`).join("")}</details>` : "";
  const w = g.watch;
  const strikes = strikesHTML(w, g.tone);
  const foot = g.foot ? `<div class="mute" style="margin-top:8px;font-size:12px">${esc(g.foot)}</div>` : "";
  const q = g.quality;  // user, 2026-12-09: STRONG / NORMAL / WEAK from the last hour and the day so far
  const qual = q ? `<div class="quality q-${q.label}"><b>${esc(q.headline)}</b>${q.lines.map((l) => `<div>${esc(l)}</div>`).join("")}</div>` : "";
  setHTML("action", `<h2>${esc(g.title)}</h2>${g.lines.filter(Boolean).map((l) => `<div class="line">${esc(l)}</div>`).join("")}${qual}${strikes}${warns}${btns}${nt}${foot}`);
  $("action").className = "action tone-" + g.tone + (w && w.lean ? " lean-" + w.lean : "");
  const wb = g.watching;
  $("watchbox").style.display = wb ? "" : "none";
  if (wb) setHTML("watchbox", `<h2>${esc(wb.title)}</h2>${wb.lines.map((l) => `<div class="line">${esc(l)}</div>`).join("")}${strikesHTML(wb.watch, "observe")}`);
  if (g.tone !== lastTone) { if (g.tone === "signal") beep(880); if (g.tone === "exit") beep(440); lastTone = g.tone; }
}

function strikesHTML(w, tone) {
  let strikes = "";
  if (w && w.strikes && w.strikes.length) {
    const nm = (sd) => (sd === "CE" ? "CALL" : "PUT");
    strikes = `<div class="watch"><div class="mute" style="margin-bottom:4px">${w.lean ? "Strikes I'm watching" : "At-the-money options"} · NIFTY ${fmt(w.spot)}</div>
      <table>${w.strikes.map((x) => `<tr class="${x.pick ? "pick" : ""}"><td>${x.strike} ${nm(x.side)}</td><td class="mute">${x.kind}</td>
        <td>₹${fmt(x.ltp)}</td><td class="mute">${x.move_needed ? "+20 needs NIFTY " + (x.side === "CE" ? "+" : "−") + Math.round(x.move_needed) : ""}</td>
        <td>${x.pick ? "← my pick" : ""}</td></tr>`).join("")}</table>
      ${w.plan ? `<div class="plan">${tone === "watch" ? "If the signal comes" : "Next setup would be tracked (not counted)"}: BUY <b>${w.plan.qty}</b> qty (${w.plan.lots} lot) of <b>${esc(w.plan.contract)}</b> near ₹${fmt(w.plan.entry)} ·
        target ≈ ₹${fmt(w.plan.target)} · stop ≈ ₹${fmt(w.plan.sl)}</div>` : ""}</div>`;
  }
  return strikes;
}

function renderScore() {
  const m = S.summary;
  const tile = (label, val, cls = "") => `<div class="tile"><small>${label}</small><b class="${cls}">${val}</b></div>`;
  setHTML("score",
    tile("CALL signals", m.call_signals) + tile("PUT signals", m.put_signals) + tile("Trades taken", m.trades) +
    tile("Won", m.wins, m.wins ? "pos" : "") + tile("Lost", m.losses, m.losses ? "neg" : "") +
    tile("Profit booked", inr(m.profit_booked), m.profit_booked ? "pos" : "") + tile("Loss booked", inr(m.loss_booked), m.loss_booked ? "neg" : "") +
    tile("Net P&L today", inr(m.net, true), m.net > 0 ? "pos" : m.net < 0 ? "neg" : ""));
}

function renderStrength() {
  if (!$("detailsBox").open) return;
  const st = (S.snapshot || {}).strength, cfg = S.strength_cfg || {};
  if (!st) { setHTML("strength", `<div class="mute">Waiting for a closed 5-min candle…</div>`); $("strengthHdr").textContent = ""; return; }
  $("strengthHdr").textContent = S.last_eval_bar ? `${tIST(S.last_eval_bar)} candle · enters at ${cfg.enter_at ?? 9}+` : "";
  const bar = (n, cls) => `<div class="bar" style="height:10px;flex:1"><i style="width:${(100 * n) / st.total}%;background:var(--${cls})"></i></div>`;
  const chip = (x) => `<span class="chip ${x.vote === "CE" ? "c-ce" : x.vote === "PE" ? "c-pe" : ""}" title="${esc(x.detail)}">${x.vote === "CE" ? "▲" : x.vote === "PE" ? "▼" : "·"} ${esc(x.name)}${x.optional ? " (optional)" : ""} <small>${esc(x.detail)}</small></span>`;
  setHTML("strength",
    `<div style="display:flex;gap:10px;align-items:center"><b class="pos" style="width:120px">CALL ${st.CE}/${st.total}</b>${bar(st.CE, "up")}</div>
     <div style="display:flex;gap:10px;align-items:center;margin-top:6px"><b class="neg" style="width:120px">PUT ${st.PE}/${st.total}</b>${bar(st.PE, "down")}</div>
     <div class="chips">${st.items.map(chip).join("")}</div>`);
}



const OPEN = {};  // keeps expandable panels open across the 2-second refresh
const CH = [["brokerage", "Brokerage (Groww, ₹20 × 2 orders)"], ["stt", "STT (0.1% on sell)"], ["exchange", "NSE transaction charge"],
  ["gst", "GST (18%)"], ["stamp", "Stamp duty (buy)"], ["sebi", "SEBI turnover fee"], ["ipft", "IPFT (NSE)"]];
const chTip = (c) => CH.map(([k, n]) => `${n}: ₹${fmt(c[k])}`).join("\n") + `\nTotal: ₹${fmt(c.total)}`;
function chargesTable(T) {
  const cols = [["taken", "Taken"], ["missed", "Missed"], ["watched", "Watch only"], ["all", "Whole day"]].filter(([k]) => T[k].trades);
  if (!cols.length) return "";
  const head = cols.map(([, n]) => `<th>${n}</th>`).join("");
  const body = CH.map(([k, n]) => `<tr><td>${n}</td>${cols.map(([c]) => `<td>₹${fmt(T[c].charges[k])}</td>`).join("")}</tr>`).join("");
  const line = (label, f, cls) => `<tr class="${cls || ""}"><td>${label}</td>${cols.map(([c]) => `<td>${f(T[c])}</td>`).join("")}</tr>`;
  return `<details class="chg" ${OPEN.chg ? "open" : ""} ontoggle="OPEN.chg=this.open"><summary>Money &amp; charges breakdown</summary><table class="tl">
    <tr><th>Item</th>${head}</tr>
    ${line("Money needed (largest single trade)", (x) => inr(x.money_max))}
    ${line("Money cycled through trades (sum of buys)", (x) => inr(x.money_total))}
    ${body}
    ${line("<b>Total charges</b>", (x) => `<b>₹${fmt(x.charges.total)}</b>`, "sum")}
    ${line("P&amp;L before charges", (x) => inr(x.net + x.open_pnl, true))}
    ${line("<b>Net after charges</b>", (x) => `<b class="${x.net_after >= 0 ? "pos" : "neg"}">${inr(x.net_after, true)}</b>`, "sum")}
  </table><div class="faint" style="margin-top:6px">Charges are estimates from config/charges.yaml (₹20/order brokerage, STT 0.1% on sell, NSE 0.03503%, SEBI, IPFT, stamp 0.003% on buy, GST 18%). Check one Groww contract note and edit the file if they differ. Open trades are priced as if sold now.</div></details>`;
}
// user, 2026-12-11: each instrument's own hours (Natural Gas 9:00–23:55, last entry 22:30); NIFTY's are the defaults
const H = () => (S && S.instrument && S.instrument.hours) || { open: "9:15", close: "15:30", last_entry: "14:45", opening_end: "9:30", first_hour_end: "10:30", observe_square_off: "15:29" };
const KIND = { taken: ["Counted", "b-taken"], missed: ["Missed · desk off", "b-missed"], get watched() { return [`Watched after ${H().last_entry} · not counted`, "b-watched"]; } };
function renderGlitches() {
  const G = S.glitches || [];
  const open = G.filter((g) => g.open).length;
  $("glitchHdr").textContent = G.length ? `${G.length} glitch${G.length === 1 ? "" : "es"} today${open ? ` · ${open} ongoing` : ""}` : "";
  if (!G.length) { setHTML("glitches", `<div class="healthy">● All ${BRK()} data calls worked today.</div>`); return; }
  setHTML("glitches", G.map((g) => `<div class="gl"><span class="t">${g.start}${g.end ? " → " + g.end.slice(0, 5) : ""}</span>
    <span><b>${esc(g.what)}</b> ${g.kind === "slow" ? "was slow" : "failed"} ${g.count}× <span class="faint">· ${esc(g.error)}</span></span>
    <span class="${g.open ? "open" : "faint"}">${g.open ? "ongoing" : "recovered after " + g.minutes + " min"}</span></div>`).reverse().join("") +
    `<div class="faint" style="margin-top:8px">While a glitch lasts the desk retries every few seconds; failed candle history is replaced by candles built from live prices.</div>`);
}

function renderDay() {   // page 1 shows only the counts; the full trade cards live on /trades (user, 2026-12-09)
  const T = S.timeline;
  if (!T) return;
  const c = (dot, n, x) => x.trades ? `<em><i class="dot k-${dot}"></i> ${n} ${x.trades} · ${x.wins}✓ ${x.losses}✗ · <b class="${x.net > 0 ? "pos" : x.net < 0 ? "neg" : ""}">${inr(x.net, true)}</b></em>` : "";
  const live = T.rows.some((r) => r.status === "open");
  setHTML("day", (c("taken", "Counted", T.taken) + c("watched", `Watched after ${H().last_entry}`, T.watched)
    + (live ? `<em style="color:#64aaff">● a trade is running</em>` : "")) || `<em>No trades yet today${S.market_open ? "" : ` · waiting for the market to open at ${H().open}`}</em>`);
}


function renderPractice() {
  if (!S.dry_run) { setHTML("practicebar", ""); return; }
  const d = S.dry, pct = Math.round(100 * (S.day_progress || 0));
  setHTML("practicebar", `<div class="practicebar"><b>PRACTICE ${d.scenario === "bull" ? "CALL" : "PUT"} DAY</b>
    <span class="mute">${tIST(S.now)} · ${d.speed}× speed${d.paused && !S.dry_done ? " · paused for your decision" : ""}</span>
    <div class="bar"><i style="width:${pct}%"></i></div>
    ${S.dry_done ? "" : `<button onclick="dryCtl({action:'${d.paused ? "resume" : "pause"}'})">${d.paused ? "Resume" : "Pause"}</button>
    <button onclick="dryCtl({speed:${d.speed >= 300 ? 120 : 300}})">${d.speed >= 300 ? "Normal speed" : "Faster"}</button>`}
    <button onclick="stopPractice()">Back to live</button></div>`);
}

// ── details (collapsed by default) ──
function renderDetails() {
  if (!$("detailsBox").open) return;
  const snap = S.snapshot || {};
  setHTML("snap", Object.keys(snap).filter((id) => id !== "strength").map((id) => {
    const s = snap[id];
    return `<div style="margin-bottom:10px"><b class="${s.side === "CE" ? "pos" : "neg"}">${s.side === "CE" ? "CALL" : "PUT"} setup</b> <span class="mute">${s.passed} of ${s.total} met</span>
      ${s.conditions.map((c) => `<div class="chk ${c.pass ? "ok" : "no"}">${c.pass ? "✓" : "·"} ${esc(c.tf)} ${esc(c.a)} ${esc(c.op)} ${c.b == null ? "" : esc(c.b)}
        <span class="mute">(${c.b == null ? fmt(c.a_val) : fmt(c.a_val) + " vs " + fmt(c.b_val)})</span></div>`).join("")}</div>`;
  }).join("") || "—");
  $("evalBar").textContent = S.last_eval_bar ? `last closed candle ${tIST(S.last_eval_bar)}` : "";
  const cv = S.chain_view;
  if (cv) {
    const sm = cv.summary;
    const side = (sd) => cv.checks[sd].map((c) => `<div class="chk ${c.pass ? "ok" : "no"}">${c.pass ? "✓" : "✗"} ${esc(c.rule)}: ${esc(c.detail)}</div>`).join("");
    setHTML("chainRead", `<div>PCR <b>${fmt(sm.pcr, 3)}</b> · support <b class="pos">${sm.support}</b> · resistance <b class="neg">${sm.resistance}</b> · ATM IV ${fmt(sm.atm_iv)} → <b>${esc(cv.band)}</b> strikes · expiry ${esc(sm.expiry)}</div>
      <div style="margin-top:8px"><b class="pos">CALL side</b>${side("CE")}</div><div style="margin-top:6px"><b class="neg">PUT side</b>${side("PE")}</div>`);
    $("chainHdr").textContent = `spot ${fmt(sm.spot)}`;
    setHTML("chain", `<table><tr><th>CE OI</th><th>CE IV</th><th>CE Δ</th><th>CE ₹</th><th style="text-align:center">Strike</th><th>PE ₹</th><th>PE Δ</th><th>PE IV</th><th>PE OI</th></tr>
      ${S.chain_rows.map((r) => `<tr class="${r.strike === sm.atm ? "atm" : ""}"><td class="${r.strike === sm.resistance ? "wall" : ""}">${lakh(r.CE.oi)}</td><td>${fmt(r.CE.iv, 1)}</td><td>${fmt(r.CE.delta, 2)}</td><td>${fmt(r.CE.ltp)}</td>
        <td style="text-align:center"><b>${r.strike}</b></td><td>${fmt(r.PE.ltp)}</td><td>${fmt(r.PE.delta, 2)}</td><td>${fmt(r.PE.iv, 1)}</td><td class="${r.strike === sm.support ? "wall" : ""}">${lakh(r.PE.oi)}</td></tr>`).join("")}</table>`);
  }
  setHTML("log", S.signals.slice(0, 12).map((s) => `<div class="chk"><b class="${s.side === "CE" ? "pos" : "neg"}">${s.side === "CE" ? "CALL" : "PUT"}</b> ${tIST(s.close_time)} · ${esc(s.status)}${s.contract ? " · " + esc(s.contract) : ""}
    ${(s.filtered_by || []).map((f) => `<div class="mute">✗ ${esc(f)}</div>`).join("")}</div>`).join("") || '<div class="mute">No setups yet.</div>');
  const g = S.guardrails;
  setHTML("guard", ["capital_inr", "default_lots", "max_trades_per_day", "max_daily_profit_inr", "max_daily_loss_inr", "mode"].map((k) => `${k}: <b>${esc(g[k])}</b>`).join(" · "));
}

async function refresh() {
  let r;
  try { r = await fetch("/api/state"); } catch { $("feed").textContent = "desk offline"; $("feed").className = "pill bad"; return false; }
  if (!r.ok) { $("feed").textContent = "desk error · retrying"; $("feed").className = "pill bad"; return false; }  // not a Groww login problem
  try { S = await r.json(); } catch { $("feed").textContent = "desk error · retrying"; $("feed").className = "pill bad"; return false; }
  $("price").textContent = fmt(S.spot);
  renderLevels();
  renderLive();
  $("clock").textContent = new Date((S.now + IST) * 1000).toISOString().slice(11, 16) + " IST";
  if (S.day) { $("date").textContent = S.day.label; $("expiry").style.display = S.day.expiry_day ? "" : "none"; }
  if (S.dry_run) { $("feed").textContent = "PRACTICE (scripted data)" + (S.auto ? " · AUTO" : ""); $("feed").className = "pill practice"; }
  else if (S.auth.authorized && !S.status) { $("feed").textContent = `${BRK()} connected ✓`; $("feed").className = "pill ok"; }
  else { $("feed").textContent = `${BRK()} not connected`; $("feed").className = "pill bad"; }
  $("authBtn").style.display = S.auth.authorized ? "none" : "";
  $("authBtn").textContent = `Connect ${BRK()}`;
  renderBroker();
  const killed = !!(S.guardrails && S.guardrails.kill_switch && !S.dry_run);
  // user, 2026-12-11: Trading button first; Paper / Live only while trading is started, one at a time
  $("killBtn").textContent = killed ? "▶ Start trading" : "■ Stop trading";
  $("killBtn").className = killed ? "resume" : "danger";
  $("modes").hidden = killed; $("stopnote").hidden = !killed;
  // user, 2026-12-11: off market hours there is nothing to start or stop: show when it opens instead (controls from 15 min before)
  const ses = S.session || {}, off = !S.dry_run && ses.can_trade === false;
  $("killBtn").hidden = off; if (off) { $("modes").hidden = true; $("stopnote").hidden = true; }
  $("offnote").hidden = !off;
  if (off) $("offnote").innerHTML = `<span class="mood">${ses.weekend ? "🏖️" : "🌙"}</span><span><b>Off hours</b> · market opens ${ses.opens_label}`
    + ` · trading buttons appear ${ses.unlock_label}${ses.weekend ? " · have a great weekend 👍" : " · see you then 👍"}</span>`;
  renderPractice(); renderAction(); renderScalp(); renderStrength(); renderScore(); renderDay(); renderGlitches(); renderDetails();
  if (window.tradePop) window.tradePop(S);   // trade pop-up: place by hand if the automatic order fails (2026-12-13)
  return true;
}

async function approve(id) {
  const r = await post(`/api/signals/${id}/approve`);
  if (!r.ok) alert("Could not track: " + JSON.stringify((await r.json()).detail));
  tickAll();
}
async function reject(id) { await post(`/api/signals/${id}/reject`); tickAll(); }
async function dryCtl(b) { await post("/api/dryrun/control", b); tickAll(); }
async function startPractice(scenario) {
  setHTML("action", "<h2>Preparing practice day…</h2>");
  await post("/api/dryrun/start", { scenario, speed: 120 });
  tickAll();
}
async function stopPractice() { await post("/api/dryrun/stop"); tickAll(); }
$("authBtn").onclick = () => { location.href = S && S.auth && S.auth.broker === "dhan" ? "/live" : "/auth/login"; };
// user, 2026-12-14: broker drop-down (Groww / Dhan). Data and live orders come from the chosen broker; locked while Live is ON.
function BRK() { return (S && S.broker && S.broker.label) || "Groww"; }
function renderBroker() {
  const sel = $("brokerSel"), b = S.broker || {};
  if (!sel || document.activeElement === sel) return;
  if (b.key) sel.value = b.key;
  const lock = !!(S.live && S.live.on);
  sel.disabled = lock;
  sel.title = lock ? `Live is ON with ${BRK()}: switch Live OFF to change the broker` : "Broker this desk connects to: market data, and real orders when Live is ON";
}
$("brokerSel").onchange = async (ev) => {
  const want = ev.target.value, name = ev.target.selectedOptions[0].textContent;
  if (!confirm(`Connect this desk to ${name}? Market data will come from ${name}, and with Live ON real orders go to ${name}. `
    + `Its login, IP and balance are checked on the Live page.`)) { renderBroker(); return; }
  const r = await post("/api/broker", { broker: want });
  if (!r.ok) { alert("Broker not changed: " + ((await r.json()).detail || r.status)); tickAll(); return; }
  await tickAll();
  if (S && S.auth && !S.auth.authorized && want === "dhan" && confirm("Dhan isn't connected yet. Open the Live page to save your Dhan login?"))
    location.href = "/live";
};
$("paperBtn").onclick = async () => {
  if (!(S && S.live && S.live.on)) return;   // already paper
  if (!confirm(`Switch to PAPER trading? New trades will be paper only (no ${BRK()} orders). An open live trade is still managed.`)) return;
  await post("/api/mode", { mode: "paper" }); tickAll();
};
$("killBtn").onclick = async () => {
  const on = !(S && S.guardrails && S.guardrails.kill_switch);
  if (on && !confirm("STOP trading? No new trades at all: no paper and no live (Live is switched off). Open trades are still managed until they close. Start again with the same button.")) return;
  if (!on && !confirm("START trading? The desk takes new trades when your rules pass, in PAPER mode. Switch to Live from the Live button.")) return;
  await post("/api/kill", { on }); tickAll();
};
$("detailsBox").addEventListener("toggle", () => refresh());

async function tickAll() { if (await refresh()) await Promise.all([loadCandles("5m"), loadCandles("15m")]); }
tickAll();
setInterval(tickAll, 1500);

// user, 2026-12-09: the 9:15–9:30 result has its own box (frozen at 9:30); the box below it is the live trend only

// user, 2026-12-09: small tiles, two per row: 9:15–9:30, 9:15–10:30, then one per hour to 14:30, and the premium pulse
function renderTiles() {
  const pts = (x) => x == null ? "—" : `<b class="${x > 0 ? "pos" : x < 0 ? "neg" : ""}">${x > 0 ? "+" : ""}${x}</b>`;
  const kindOf = (v) => !v ? "wait" : /GREEN/.test(v) ? "green" : /RED/.test(v) ? "red" : /CHOPPY/.test(v) ? "choppy" : "neutral";
  const tile = (k, head, verdict, body) => `<div class="vtile k-${k}"><h3>${head}</h3><div class="v">${verdict}</div>${body}</div>`;
  const out = [];
  const o = S.opening;
  if (o) {
    const v = o.verdict ? esc(o.verdict.replace(" · no clear side", "")) : `⏳ at ${H().opening_end}`;
    const side = !o.verdict ? "" : o.side === "CE" ? "→ <b>CALL side leads</b>" : o.side === "PE" ? "→ <b>PUT side leads</b>" : "→ <b>no clear side</b>";
    out.push(tile(kindOf(o.verdict), `${H().open} – ${H().opening_end}${o.done ? "" : " · live"}`, v,
      `<div class="why">NIFTY ${o.move >= 0 ? "rose" : "fell"} <b>${Math.abs(o.move).toFixed(0)} pts</b> in a <b>${o.range.toFixed(0)}-pt</b> swing.
       ${o.verdict ? `Indicators: <b>${o.ce}</b> of ${o.total} for CALL, <b>${o.pe}</b> for PUT ${side}` : ""}</div>`));
  }
  const bold = (x) => esc(x || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const h = S.first_hour;
  if (h) {
    // user, 2026-12-10: observe 9:15–9:45, then a running "so far" verdict (9:15 → now), final at 10:30
    const head = `${H().open} – ${esc(h.at)}${h.done ? "" : h.live_verdict ? ` · so far till ${esc(h.upto)}` : " · observing"}`;
    out.push(tile(h.done ? kindOf(h.verdict) : h.live_verdict ? kindOf(h.live_verdict) : "wait", head,
      h.verdict ? esc(h.verdict.replace(" DAY", "").replace(" (CALL side)", "").replace(" (PUT side)", ""))
        : h.live_verdict ? esc(h.live_verdict) : `👀 Observing`,
      h.done ? `<div class="why">${bold(h.reason)}</div>
        <div class="tr">${/CHOPPY/.test(h.verdict || "") ? "<b>Choppy start</b>: trades are still taken on the rules, take care" : "Trending start: the rules' trades on this side are favoured"}</div>`
        : h.live_verdict ? `<div class="why">${bold(h.live_reason)}</div><div class="tr faint">Updates every 5 min · final verdict at ${esc(h.at)}</div>`
        : `<div class="why">NIFTY so far ${pts(h.net)} in a <b>${h.range}</b>-pt swing</div><div class="tr faint">First verdict at ${esc(h.observe_until)}, final at ${esc(h.at)}</div>`));
  }
  for (const x of S.hours || []) {
    // user, 2026-12-10: watch the first 15 min of the hour, then a running "so far" verdict, final at the hour's end
    const obs = !x.done && (x.kind === "wait" || x.observing);
    const trades = x.kind === "wait" ? "" : `<div class="tr">${x.trade_lines.length ? x.trade_lines.map((l) => `<div>${bold(l)}</div>`).join("") : ""}${x.why_no && !obs ? `<div>${bold(x.why_no)}</div>` : ""}</div>`;
    const body = obs
      ? `<div class="why">${x.kind === "wait" ? "First candle forming…" : `NIFTY so far ${pts(x.net)} in a <b>${x.range}</b>-pt swing`}</div>
         <div class="tr faint">First verdict at ${esc(x.observe_until || "")}, final at ${esc(x.to)}</div>${trades}`
      : `<div class="why">${bold(x.reason)}</div>${x.done ? "" : `<div class="tr faint">Updates every 5 min · final at ${esc(x.to)}</div>`}${trades}`;
    const head = `${x.from} – ${x.to}${x.done ? "" : obs ? " · observing" : ` · so far till ${esc(x.upto || "")}`}`;
    out.push(tile(obs ? "wait" : x.kind, head, obs ? "👀 Observing" : esc(x.verdict) + (x.done ? "" : " so far"), body));
  }
  out.push(`<div class="legend">How each hour is judged: how much of its up-and-down swing NIFTY actually kept.
    <b>TRENDY</b> ≥ 35% · <b>NEUTRAL</b> 20–35% · <b>CHOPPY</b> &lt; 20% (${H().open}–${H().first_hour_end}: choppy &lt; 35%, the tested rule).</div>`);
  setHTML("tiles", out.join("") || `<div class="faint" style="grid-column:1/-1">⏳ No hours yet today: the first tile appears at ${H().open} and gets its verdict at ${H().opening_end}; each later hour is watched for 15 minutes, then judged as it goes.</div>`);
}

// user, 2026-12-09: conclude the day: how was the day, the trades, and 2–3 pointers (final at 15:30)
function renderDayVerdict() {
  const D = S.day_verdict;
  if (!D) { setHTML("dayv", `<div class="faint">⏳ Waiting for today's candles (from ${H().open})…</div>`); return; }
  const bold = (x) => esc(x || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const li = (xs) => `<ul>${xs.map((x) => `<li>${bold(x)}</li>`).join("")}</ul>`;
  $("dayv").className = "dayv k-" + D.kind;
  setHTML("dayv", `<h3><span>${D.final ? "Day summary · final" : "Day so far"}</span><span>${D.final ? `${H().open} – ${H().close}` : `${H().open} – ` + esc(D.at) + ` · final at ${H().close}`}</span></h3>
    <div class="dv">${esc(D.verdict)}</div><div class="why">${bold(D.reason)}</div>
    <div class="sec">How the day went</div>${li(D.story)}
    <div class="sec">Trades</div>${li(D.trades)}
    <div class="sec">What went right / wrong</div>${li(D.pointers)}`);
}

// user, 2026-12-09: the premium pulse is the main live box, 9:15–15:30, refreshed every 2 s, kept apart from the verdict tiles
function renderPulse() {
  const P = S.pulse;
  if (!P) { $("pulse").className = "pulse"; setHTML("pulse", `<div class="faint">⏳ Waiting for live premiums (${H().open}–${H().close})…</div>`); return; }
  $("pulse").className = "pulse p-" + P.tone;
  const sg = (x) => x == null ? `<span class="faint">—</span>` : `<b class="${x > 0 ? "pos" : x < 0 ? "neg" : ""}">${x > 0 ? "+" : ""}${x}</b>`;
  const cls = { ce: "c-ce", pe: "c-pe", stuck: "c-stuck", mixed: "c-mixed" };
  const cells = P.windows.map((w) => w.ready && w.side
    ? `<div class="pcell ${cls[w.side]}"><h5>${w.mins} min</h5><div class="pside">${esc(w.name)}</div>
        <div>CALL ${sg(w.ce)} · PUT ${sg(w.pe)}</div><div class="faint">NIFTY ${sg(w.spot)} · since ${esc(w.since)}</div></div>`
    : `<div class="pcell c-wait"><h5>${w.mins} min</h5><div class="pside">⏳</div><div class="faint">collecting…</div></div>`).join("");
  const side = (name, cls, xs) => `<div class="side"><table><tr><th class="${cls}">${name}</th><th>₹</th><th>1m</th><th>5m</th></tr>${(xs || []).map((x) =>
    `<tr><td>${x.strike}</td><td>${fmt(x.ltp)}</td><td>${sg(x.m1)}</td><td>${sg(x.m5)}</td></tr>`).join("")}</table></div>`;
  setHTML("pulse", `<div class="ph"><span><i class="live"></i>Premium pulse · live price action</span><span>NIFTY ${fmt(P.spot)} · ${esc(P.at)}</span></div>
    <div class="pv2">${esc(P.verdict)}</div>
    <div class="pcells">${cells}</div>
    <div class="sides">${side("CALL", "pos", P.strikes && P.strikes.ce)}${side("PUT", "neg", P.strikes && P.strikes.pe)}</div>
    <div class="foot">Prices every 2 s, ${H().open}–${H().close}. A timeframe changes its verdict only after the new reading holds (1 min: 10 s, 5 min: 20 s, 15 min: 40 s). ALL GREEN / ALL RED only when all three agree. Info only: not backtested yet.</div>`);
}


// user, 2026-12-10: yesterday's high / close / low (plain prices) and today's open (with the spot's distance) under the spot
// user, 2026-12-11: live trading on Groww: header chip + red banner for anything that needs the user
function renderLive() {
  const L = S.live; const chip = $("livechip"), ban = $("livebanner");
  if (!L || !chip) return;
  const ipBad = L.ip_ok === false;
  chip.textContent = L.on ? (ipBad ? "🔴 Live · IP changed ⚠" : "🔴 Live trading ON") : "⚡ Live trading";
  chip.className = L.on ? (ipBad ? "warn" : "on live") : "";
  const pb = $("paperBtn");
  pb.textContent = L.on ? "📝 Paper trading" : "📝 Paper trading ON";
  pb.className = L.on ? "" : "on paper";
  chip.title = L.on ? `Real orders on your ${BRK()} account` : "Switch to Live: opens the checklist (all checks must pass)";
  const now = Date.now() / 1000;
  const msgs = [];
  (L.needs_action || []).forEach((t) => msgs.push(`⚠ CLOSE ${esc(t.symbol)} YOURSELF in the ${BRK()} app: the desk's sell was rejected.`));
  if (L.on && ipBad) msgs.push(`⚠ Your internet IP changed: ${esc(L.ip_registered)} → ${esc(L.ip_now)}. ${BRK()} will reject orders, so new live trades are PAUSED. Register the new IP on ${BRK()}, then confirm it on the <a href="/live">Live page</a>.`);
  (L.alerts || []).filter((a) => a.level === "error" && now - a.t < 1800).slice(-2).forEach((a) => msgs.push(esc(a.msg)));
  ban.hidden = !msgs.length;
  ban.innerHTML = msgs.map((m) => `<div>${m}</div>`).join("");
}

function renderLevels() {
  const L = S.levels;
  if (!L) { setHTML("levels", ""); return; }
  const lv = (name, v, diff) => {   // user, 2026-12-10: only today's open shows the spot's distance
    const d = diff && v != null && S.spot != null ? S.spot - v : null;
    const rel = d == null ? "" : `<i class="${d > 0 ? "pos" : d < 0 ? "neg" : ""}">spot ${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(0)}</i>`;
    return `<div class="lv"><small>${name}</small><b>${v == null ? "—" : fmt(v)}</b>${rel}</div>`;
  };
  setHTML("levels", lv(`Yesterday high · ${esc(L.prev_day)}`, L.prev_high) + lv("Yesterday close", L.prev_close)
    + lv("Yesterday low", L.prev_low) + lv("Today open", L.today_open, true)
    // user, 2026-12-11: day range 9:15–9:35 = resistance (high) / support (low) for the S/R price-action setups
    + (L.range_high != null ? lv(`Resistance · ${esc(L.range_label)} high${L.range_done ? "" : " (forming)"}`, L.range_high, true)
       + lv(`Support · ${esc(L.range_label)} low${L.range_done ? "" : " (forming)"}`, L.range_low, true) : ""));
}


