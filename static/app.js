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
    autoSize: true, layout: { background: { color: "#161b22" }, textColor: "#8b95a3" },
    grid: { vertLines: { color: "#1f252d" }, horzLines: { color: "#1f252d" } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#262d36" }, rightPriceScale: { borderColor: "#262d36" }, crosshair: { mode: 0 },
  });
  const line = (color, w) => chart.addLineSeries({ color, lineWidth: w, priceLineVisible: false, lastValueVisible: false });
  return { chart, candles: chart.addCandlestickSeries({ upColor: "#26a69a", downColor: "#ef5350", borderVisible: false, wickUpColor: "#26a69a", wickDownColor: "#ef5350" }),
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
    const sig = S.signals.filter((s) => s.strike && ["pending", "approved", "blocked", "expired", "rejected", "skipped"].includes(s.status));
    c.candles.setMarkers(sig.map((s) => ({ time: s.bar_time + IST, position: s.side === "CE" ? "belowBar" : "aboveBar",
      color: s.side === "CE" ? "#26a69a" : "#ef5350", shape: s.side === "CE" ? "arrowUp" : "arrowDown", text: s.side === "CE" ? "CALL" : "PUT" })).sort((a, b) => a.time - b.time));
  }
  $("src15").textContent = d.feed === "dryrun" ? "practice data" : "Groww live";
}

// ── the big "what to do now" box ──
function renderAction() {
  const g = S.guide;
  let btns = "";
  if (g.tone === "signal") {
    btns = g.tracking
      ? `<div class="btns"><button class="go" onclick="approve('${g.signal_id}')">✓ I took this trade — track it</button><button onclick="reject('${g.signal_id}')">Skip this signal</button></div>`
      : `<div class="btns"><button onclick="reject('${g.signal_id}')">Skip this signal</button></div>
         <div class="warn">Tracking is off. To have the desk track trades you take, set <b>mode: paper</b> in config/guardrails.yaml.</div>`;
  }
  const warns = (g.warnings || []).map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("");
  const r = S.report;
  const nt = g.report && r && r.not_taken.length
    ? `<details style="margin-top:10px"><summary>Setups the desk did not trade (${r.not_taken.length})</summary>${r.not_taken.map((x) => `<div class="line mute">${esc(x.time)} ${x.side === "CE" ? "CALL" : "PUT"}: ${esc(x.status)}: ${esc(x.why)}</div>`).join("")}</details>` : "";
  setHTML("action", `<h2>${esc(g.title)}</h2>${g.lines.filter(Boolean).map((l) => `<div class="line">${esc(l)}</div>`).join("")}${warns}${btns}${nt}`);
  $("action").className = "action tone-" + g.tone;
  if (g.tone !== lastTone) { if (g.tone === "signal") beep(880); if (g.tone === "exit") beep(440); lastTone = g.tone; }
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

function renderTrades() {
  const rows = S.summary.trade_rows;
  $("tradesHdr").textContent = S.summary.open_pnl ? `open P&L ${inr(S.summary.open_pnl, true)}` : "";
  if (!rows.length) { setHTML("trades", `<div class="mute">No trades yet today. ${S.auto ? "Auto paper trading is ON: the desk takes and closes paper trades by itself." : "Trades you take (click “I took this trade”) appear here."}</div>`); return; }
  setHTML("trades", `<table><tr><th>Time</th><th>Side</th><th>Contract</th><th>Qty</th><th>Bought</th><th>Sold / now</th><th>Points</th><th>P&amp;L</th><th>Result</th></tr>
    ${rows.map((r) => {
      const res = r.status === "open" ? "open" : r.inr > 0 ? "✓ profit" : "✗ loss";
      return `<tr><td>${r.in}${r.out ? "–" + r.out : ""}</td><td class="${r.side === "CE" ? "pos" : "neg"}">${r.side === "CE" ? "CALL" : "PUT"}</td><td>${esc(r.contract)}</td>
        <td>${r.qty}</td><td>₹${fmt(r.entry)}</td><td>₹${fmt(r.status === "open" ? r.ltp : r.exit)}</td>
        <td class="${r.pts >= 0 ? "pos" : "neg"}">${r.pts >= 0 ? "+" : ""}${fmt(r.pts)}</td><td class="${r.inr >= 0 ? "pos" : "neg"}">${inr(r.inr, true)}</td>
        <td>${res}${r.reason ? " · " + esc(r.reason) : ""}</td></tr>`;
    }).join("")}</table>`);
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
  setHTML("snap", Object.keys(snap).map((id) => {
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
  try { S = await (await fetch("/api/state")).json(); } catch { $("feed").textContent = "desk offline"; $("feed").className = "pill bad"; return false; }
  $("price").textContent = fmt(S.spot);
  $("clock").textContent = new Date((S.now + IST) * 1000).toISOString().slice(11, 16) + " IST";
  if (S.dry_run) { $("feed").textContent = "PRACTICE (scripted data)" + (S.auto ? " · AUTO" : ""); $("feed").className = "pill practice"; }
  else if (S.auth.authorized && !S.status) { $("feed").textContent = "Groww live ✓" + (S.auto ? " · AUTO PAPER" : ""); $("feed").className = "pill ok"; }
  else { $("feed").textContent = "Groww not connected"; $("feed").className = "pill bad"; }
  $("authBtn").style.display = S.auth.authorized ? "none" : "";
  renderPractice(); renderAction(); renderScore(); renderTrades(); renderDetails();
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
$("authBtn").onclick = () => { location.href = "/auth/login"; };
$("killBtn").onclick = async () => {
  if (confirm("Stop all new trades for today? (To undo, set kill_switch: false in config/guardrails.yaml.)")) { await post("/api/kill"); tickAll(); }
};
$("detailsBox").addEventListener("toggle", () => refresh());

async function tickAll() { if (await refresh()) await Promise.all([loadCandles("5m"), loadCandles("15m")]); }
tickAll();
setInterval(tickAll, 1500);
