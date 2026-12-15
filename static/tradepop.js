// Trade pop-up (user, 2026-12-13): every trade the desk takes pops up on screen with everything needed to place it BY HAND
// (strike, premium, stop loss, target, quantity), in case the automatic order can't go out (API down, token changed,
// Groww rejected it). CALL = green, PUT = red. It also pops when a trade must be EXITED, and when Groww data stops.
// Fed by /api/state: trade_alerts + feed_alert (app/main.py). app.js calls tradePop(S) after every refresh.
(function () {
  const FRESH_ENTRY = 30 * 60, FRESH_EXIT = 15 * 60;      // don't pop old trades when the page is opened later
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const rs = (x) => (x == null ? "—" : "₹" + Number(x).toFixed(2));
  const pts = (x) => (x == null ? "" : ` (${x >= 0 ? "+" : "−"}${Math.abs(Number(x)).toFixed(1)} pts)`);
  const css = `
#tpop{position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.55);
  backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
#tpop[hidden]{display:none!important}
#tpop .card{width:min(520px,94vw);max-height:92vh;overflow:auto;border-radius:22px;background:#151517;color:#f5f5f7;
  box-shadow:0 30px 80px rgba(0,0,0,.6);border:3px solid var(--c);animation:tpIn .25s ease-out}
@keyframes tpIn{from{transform:scale(.92);opacity:0}to{transform:none;opacity:1}}
#tpop .top{background:var(--c);color:#fff;padding:16px 20px 14px;text-align:center}
#tpop .big{font-size:30px;font-weight:800;letter-spacing:-.02em;line-height:1.1}
#tpop .sub{font-size:14px;opacity:.95;margin-top:4px}
#tpop .rows{padding:8px 20px 4px}
#tpop .r{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-bottom:1px solid #2c2c2e}
#tpop .r:last-child{border-bottom:0}
#tpop .k{color:#98989f} #tpop .v{font-weight:700;text-align:right;font-variant-numeric:tabular-nums}
#tpop .v.hl{font-size:20px} #tpop .v.g{color:#30d158} #tpop .v.rd{color:#ff6961} #tpop .why{color:#98989f;font-size:12px;font-weight:400}
#tpop .st{margin:8px 20px 0;padding:11px 14px;border-radius:12px;font-weight:700;font-size:14px}
#tpop .st.placed{background:#0f2e1a;color:#30d158} #tpop .st.paper{background:#2c2c2e;color:#e5e5ea}
#tpop .st.pending{background:#2e2a0f;color:#ffd60a}
#tpop .st.manual{background:#ff453a;color:#fff;font-size:16px}
#tpop .card{position:relative} #tpop .card.old{animation:none}
#tpop .x{position:absolute;top:10px;right:10px;flex:none;width:34px;height:34px;padding:0;border-radius:50%;background:rgba(0,0,0,.35);color:#fff;font:700 18px/34px inherit;text-align:center}
#tpop .snd{margin:8px 20px 0;padding:9px 12px;border-radius:12px;background:#3a2f00;color:#ffd60a;font-size:13px;font-weight:600;cursor:pointer}
#tpop .btns{display:flex;gap:10px;padding:16px 20px 18px}
#tpop button{flex:1;border:0;border-radius:12px;padding:12px;font:700 15px inherit;cursor:pointer}
#tpop .ok{background:#f5f5f7;color:#000} #tpop .cp{background:#2c2c2e;color:#f5f5f7}
#tpop .more{color:#98989f;font-size:12px;text-align:center;padding:0 20px 12px}`;
  // user, 2026-12-13 (2): no flashing (no tab-title blink, no blinking bar, no re-animation); a ✕ close button; the pop-up
  // stays on screen until it is closed; a continuous alarm sound plays until then.
  let box, shownKey = null, lastHtml = "", ctx = null, alarm = null, lastDry = null;
  const seen = {};                       // every pop-up shown, kept until closed even if the trade/data state moves on

  function ensure() {
    if (box) return;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    box = document.createElement("div"); box.id = "tpop"; box.hidden = true; document.body.appendChild(box);
    const unlock = () => { audio(); if (ctx && ctx.state !== "running") ctx.resume().then(() => { lastHtml = ""; }); };
    ["click", "keydown", "touchstart"].forEach((e) => document.addEventListener(e, unlock, true));
  }
  const instKey = (S) => (S.instrument && (S.instrument.key || S.instrument.name)) || "NIFTY";
  const ackKey = (S, k) => `tp-ack:${instKey(S)}:${k}`;
  const acked = (S, k) => localStorage.getItem(ackKey(S, k)) === "1";

  function audio() {
    if (!ctx) try { ctx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { ctx = null; }
    return ctx;
  }
  function ring() {                      // one alarm burst: high-low-high-low, loud enough to hear across the room
    const a = audio(); if (!a || a.state !== "running") return;
    [0, 0.18, 0.36, 0.54].forEach((d, i) => {
      const o = a.createOscillator(), g = a.createGain();
      o.type = "square"; o.frequency.value = i % 2 ? 784 : 1175; o.connect(g); g.connect(a.destination);
      const t0 = a.currentTime + d;
      g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(0.25, t0 + 0.02);
      g.gain.setValueAtTime(0.25, t0 + 0.14); g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.17);
      o.start(t0); o.stop(t0 + 0.18);
    });
  }
  // user, 2026-12-13 (3): the continuous alarm only when automation FAILED (order not placed on Groww, SELL failed, Groww
  // data stopped); a normal entry/exit pop-up plays ONE chime. Closing the pop-up always stops the sound.
  const urgent = (x) => x.kind === "feed" || !!(x.a && x.a.action === "manual");
  const chimed = new Set();
  const FEED_RING_MS = 5000, FEED_SHOW_MS = 15000, feedTimers = {};   // Groww-data warning: ring 5 s, show 15 s
  function startAlarm() { if (!alarm) { ring(); alarm = setInterval(ring, 1300); } }
  function stopAlarm() { if (alarm) { clearInterval(alarm); alarm = null; } }
  const soundOff = () => !ctx || ctx.state !== "running";

  function expLabel(a) {
    if (!a.expiry) return "";
    const d = new Date(a.expiry + "T12:00:00+05:30");
    return d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }) + (a.expiry_day ? " · EXPIRY TODAY" : "");
  }
  function orderText(a) {
    return `BUY ${a.contract}${a.symbol ? " (" + a.symbol + ")" : ""} · qty ${a.qty} (${a.lots} lot) · at ${rs(a.buy_at)} · `
      + `Stop loss ${rs(a.sl)} · Target ${rs(a.target)}`;
  }

  // what to show now: a trade to place by hand > a new trade > an exit > Groww data down
  function pick(S) {
    const now = S.now, out = [];
    for (const a of S.trade_alerts || []) {
      if (a.status === "open") {
        if (a.action === "manual") out.push({ k: `${a.id}:manual`, kind: "manual", a, rank: 0 });
        else if (now - a.opened < FRESH_ENTRY) out.push({ k: `${a.id}:entry`, kind: "entry", a, rank: 1 });
      } else if (a.closed && now - a.closed < FRESH_EXIT) out.push({ k: `${a.id}:exit`, kind: "exit", a, rank: 2 });
    }
    if (S.feed_alert) out.push({ k: `feed:${Math.floor(S.feed_alert.since || 0)}`, kind: "feed", f: S.feed_alert, rank: 3 });
    for (const x of out) if (seen[x.k]) seen[x.k] = x;            // refresh what's on screen with the latest numbers
    const keys = new Set(out.map((x) => x.k));
    for (const k in seen) if (!keys.has(k)) out.push(seen[k]);     // shown before: stays until closed
    const todo = out.filter((x) => !acked(S, x.k)).sort((x, y) => x.rank - y.rank);
    const keep = todo.find((x) => x.k === shownKey);               // don't jump away from the one being read…
    const fail = todo.find((x) => urgent(x));                      // …unless automation failed: that comes first
    const cur = keep && (urgent(keep) || !fail) ? keep : (fail || todo[0]);
    return { cur, more: todo.length - 1 };
  }

  function html(x, S) {
    const BN = (S && S.broker && S.broker.label) || "Groww";   // user, 2026-12-14: Groww or Dhan (broker drop-down)
    if (x.kind === "feed") {
      return `<div class="card" data-k="${esc(x.k)}" style="--c:#ff9f0a"><div class="top"><div class="big">⚠ ${BN} data stopped</div>
        <div class="sub">The desk can't see the market right now, so it can't spot new trades.</div></div>
        <div class="rows"><div class="r"><span class="k">Why</span><span class="v">${esc(x.f.why)}</span></div>
        <div class="r"><span class="k">What to do</span><span class="v">Watch NIFTY in the ${BN} app yourself; if the login expired,
        ${BN === "Groww" ? "click Authorize with Groww on this page" : "save a new Dhan access token on the Live page"}.</span></div></div>
        <div class="more">This warning closes by itself in 15 seconds.</div>
        <div class="btns"><button class="ok" data-ack="${esc(x.k)}">OK, I'm watching</button></div></div>`;
    }
    const a = x.a, call = a.side === "CE", c = call ? "#1f9d4c" : "#d93025";
    if (x.kind === "exit") {
      const win = (a.exit_premium || 0) >= a.buy_at;
      return `<div class="card" data-k="${esc(x.k)}" style="--c:${c}"><div class="top"><div class="big">EXIT · SELL ${esc(a.contract)}</div>
        <div class="sub">${call ? "CALL" : "PUT"} trade from ${esc(a.time)} closed at ${esc(a.closed_time)} · ${esc(a.exit_reason || "")}</div></div>
        <div class="rows">
          <div class="r"><span class="k">Sell at</span><span class="v hl ${win ? "g" : "rd"}">${rs(a.exit_premium)}${pts((a.exit_premium || 0) - a.buy_at)}</span></div>
          <div class="r"><span class="k">Quantity</span><span class="v">${a.qty} (${a.lots} lot)</span></div></div>
        <div class="st ${a.action === "placed" ? "placed" : "manual"}">${a.action === "placed" ? `✅ The desk closed it on ${BN}.`
          : `If you bought this by hand, SELL it now in the ${BN} app.`}</div>
        <div class="btns"><button class="ok" data-ack="${esc(x.k)}">Done</button></div></div>`;
    }
    const st = { placed: "✅ " + a.action_why, paper: "📝 " + a.action_why, pending: "⏳ " + a.action_why,
                 manual: "⚠ " + a.action_why + ` — PLACE IT MANUALLY IN ${BN.toUpperCase()} NOW` }[a.action] || a.action_why;
    return `<div class="card" data-k="${esc(x.k)}" style="--c:${c}"><div class="top">
        <div class="big">${call ? "🟢 CALL SIDE · BUY CE" : "🔴 PUT SIDE · BUY PE"}</div>
        <div class="sub">${esc(a.time)} IST · NIFTY ${a.spot != null ? Number(a.spot).toFixed(2) : ""} · setup ${esc(a.setup || "")}</div></div>
      <div class="rows">
        <div class="r"><span class="k">Strike</span><span class="v hl">${esc(a.contract)}</span></div>
        <div class="r"><span class="k">Expiry</span><span class="v">${esc(expLabel(a))}${a.symbol ? `<div class="why">${esc(a.symbol)}</div>` : ""}</span></div>
        <div class="r"><span class="k">Buy at (premium)</span><span class="v hl">${rs(a.buy_at)}${a.fill ? `<div class="why">${BN} fill ${rs(a.fill)}</div>` : ""}</span></div>
        <div class="r"><span class="k">Stop loss</span><span class="v hl rd">${rs(a.sl)}${pts(-(a.sl_pts ?? (a.buy_at - a.sl)))}</span></div>
        <div class="r"><span class="k">Target</span><span class="v hl g">${rs(a.target)}${pts(a.target_pts ?? (a.target - a.buy_at))}
          ${a.target_why ? `<div class="why">${esc(a.target_why)}</div>` : ""}${a.trailing ? `<div class="why">trailing stop on</div>` : ""}</span></div>
        <div class="r"><span class="k">Quantity</span><span class="v">${a.lots} lot × ${a.lot_size || (a.qty / a.lots)} = ${a.qty}</span></div>
      </div>
      <div class="st ${a.action}">${esc(st)}</div>
      <div class="btns"><button class="cp" data-copy="${esc(orderText(a))}">Copy order</button>
        <button class="ok" data-ack="${esc(x.k)}">${a.action === "manual" ? "I placed it" : "Got it"}</button></div></div>`;
  }

  window.tradePop = function (S) {
    if (!S) return;
    ensure();
    if (lastDry !== null && lastDry !== !!S.dry_run) {   // practice day started/ended: its pop-ups are not real trades
      for (const k in seen) delete seen[k];
      shownKey = null; lastHtml = "";
    }
    lastDry = !!S.dry_run;
    const { cur, more } = pick(S);
    if (!cur) { box.hidden = true; shownKey = null; lastHtml = ""; stopAlarm(); return; }
    const isNew = shownKey !== cur.k;
    if (isNew) { shownKey = cur.k; seen[cur.k] = cur; }
    let h = html(cur, S);
    if (more > 0) h = h.replace(/<\/div>$/, `<div class="more">${more} more after this one</div></div>`);
    if (soundOff()) h = h.replace(/<div class="btns">/, `<div class="snd">🔇 Sound is blocked by the browser: click here once to turn the alarm on.</div><div class="btns">`);
    h = h.replace(/(<div class="card"[^>]*>)/, `$1<button class="x" title="Close" data-ack="${esc(cur.k)}">✕</button>`);
    if (h !== lastHtml || isNew) {        // rebuild only when something changed, so nothing blinks
      const scroll = box.querySelector(".card") ? box.querySelector(".card").scrollTop : 0;
      box.innerHTML = h; lastHtml = h;
      const card = box.querySelector(".card");
      if (!isNew) { card.classList.add("old"); card.scrollTop = scroll; }
      box.querySelectorAll("[data-ack]").forEach((b) => b.onclick = (e) => {
        e.stopPropagation();
        const k = b.dataset.ack, id = k.split(":")[0];
        localStorage.setItem(ackKey(S, k), "1");
        if (!k.endsWith(":exit") && !k.startsWith("feed:")) ["entry", "manual"].forEach((p) => localStorage.setItem(ackKey(S, `${id}:${p}`), "1"));
        (feedTimers[k] || []).forEach(clearTimeout); delete feedTimers[k];
        delete seen[k]; shownKey = null; lastHtml = ""; stopAlarm(); window.tradePop(S);
      });
      box.querySelectorAll("[data-copy]").forEach((b) => b.onclick = async () => {
        try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = "Copied ✓"; } catch (e) { prompt("Copy the order:", b.dataset.copy); }
      });
    }
    box.hidden = false;
    // user, 2026-12-14: the "Groww data stopped" warning rings for 5 s only and closes itself after 15 s
    if (cur.kind === "feed") {
      if (isNew && !feedTimers[cur.k]) {
        const k = cur.k;
        startAlarm();
        feedTimers[k] = [setTimeout(stopAlarm, FEED_RING_MS), setTimeout(() => {
          localStorage.setItem(ackKey(S, k), "1"); delete seen[k]; delete feedTimers[k];
          if (shownKey === k) { shownKey = null; lastHtml = ""; stopAlarm(); box.hidden = true; }
        }, FEED_SHOW_MS)];
      }
      return;
    }
    if (urgent(cur)) startAlarm();        // automation failed: keeps ringing every 1.3 s until the pop-up is closed
    else { stopAlarm(); if (!chimed.has(cur.k) && !soundOff()) { chimed.add(cur.k); ring(); } }   // normal: one chime
  };
})();
