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
#tpop .st.manual{background:#ff453a;color:#fff;font-size:16px;animation:tpBlink 1s steps(2) infinite}
@keyframes tpBlink{50%{filter:brightness(1.35)}}
#tpop .btns{display:flex;gap:10px;padding:16px 20px 18px}
#tpop button{flex:1;border:0;border-radius:12px;padding:12px;font:700 15px inherit;cursor:pointer}
#tpop .ok{background:#f5f5f7;color:#000} #tpop .cp{background:#2c2c2e;color:#f5f5f7}
#tpop .more{color:#98989f;font-size:12px;text-align:center;padding:0 20px 12px}`;
  let box, shownKey = null, flash = null, baseTitle = null;

  function ensure() {
    if (box) return;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    box = document.createElement("div"); box.id = "tpop"; box.hidden = true; document.body.appendChild(box);
  }
  const instKey = (S) => (S.instrument && (S.instrument.key || S.instrument.name)) || "NIFTY";
  const ackKey = (S, k) => `tp-ack:${instKey(S)}:${k}`;
  const acked = (S, k) => localStorage.getItem(ackKey(S, k)) === "1";

  function beep() {
    try {
      const a = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.22, 0.44].forEach((d, i) => {
        const o = a.createOscillator(), g = a.createGain();
        o.frequency.value = i === 2 ? 1175 : 880; o.connect(g); g.connect(a.destination);
        g.gain.setValueAtTime(0.0001, a.currentTime + d); g.gain.exponentialRampToValueAtTime(0.35, a.currentTime + d + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + d + 0.18); o.start(a.currentTime + d); o.stop(a.currentTime + d + 0.2);
      });
    } catch (e) { /* audio blocked until the page was clicked once */ }
  }
  function titleFlash(txt) {
    if (flash) clearInterval(flash);
    if (baseTitle === null) baseTitle = document.title;
    let on = false;
    flash = setInterval(() => { document.title = (on = !on) ? txt : baseTitle; }, 900);
  }
  function stopFlash() {
    if (flash) { clearInterval(flash); flash = null; }
    if (baseTitle !== null) { document.title = baseTitle; baseTitle = null; }
  }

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
    const todo = out.filter((x) => !acked(S, x.k)).sort((x, y) => x.rank - y.rank);
    return { cur: todo[0], more: todo.length - 1 };
  }

  function html(x, S) {
    if (x.kind === "feed") {
      return `<div class="card" style="--c:#ff9f0a"><div class="top"><div class="big">⚠ Groww data stopped</div>
        <div class="sub">The desk can't see the market right now, so it can't spot new trades.</div></div>
        <div class="rows"><div class="r"><span class="k">Why</span><span class="v">${esc(x.f.why)}</span></div>
        <div class="r"><span class="k">What to do</span><span class="v">Watch NIFTY in the Groww app yourself; if the login expired,
        click Authorize with Groww on this page.</span></div></div>
        <div class="btns"><button class="ok" data-ack="${esc(x.k)}">OK, I'm watching</button></div></div>`;
    }
    const a = x.a, call = a.side === "CE", c = call ? "#1f9d4c" : "#d93025";
    if (x.kind === "exit") {
      const win = (a.exit_premium || 0) >= a.buy_at;
      return `<div class="card" style="--c:${c}"><div class="top"><div class="big">EXIT · SELL ${esc(a.contract)}</div>
        <div class="sub">${call ? "CALL" : "PUT"} trade from ${esc(a.time)} closed at ${esc(a.closed_time)} · ${esc(a.exit_reason || "")}</div></div>
        <div class="rows">
          <div class="r"><span class="k">Sell at</span><span class="v hl ${win ? "g" : "rd"}">${rs(a.exit_premium)}${pts((a.exit_premium || 0) - a.buy_at)}</span></div>
          <div class="r"><span class="k">Quantity</span><span class="v">${a.qty} (${a.lots} lot)</span></div></div>
        <div class="st ${a.action === "placed" ? "placed" : "manual"}">${a.action === "placed" ? "✅ The desk closed it on Groww."
          : "If you bought this by hand, SELL it now in the Groww app."}</div>
        <div class="btns"><button class="ok" data-ack="${esc(x.k)}">Done</button></div></div>`;
    }
    const st = { placed: "✅ " + a.action_why, paper: "📝 " + a.action_why, pending: "⏳ " + a.action_why,
                 manual: "⚠ " + a.action_why + " — PLACE IT MANUALLY IN GROWW NOW" }[a.action] || a.action_why;
    return `<div class="card" style="--c:${c}"><div class="top">
        <div class="big">${call ? "🟢 CALL SIDE · BUY CE" : "🔴 PUT SIDE · BUY PE"}</div>
        <div class="sub">${esc(a.time)} IST · NIFTY ${a.spot != null ? Number(a.spot).toFixed(2) : ""} · setup ${esc(a.setup || "")}</div></div>
      <div class="rows">
        <div class="r"><span class="k">Strike</span><span class="v hl">${esc(a.contract)}</span></div>
        <div class="r"><span class="k">Expiry</span><span class="v">${esc(expLabel(a))}${a.symbol ? `<div class="why">${esc(a.symbol)}</div>` : ""}</span></div>
        <div class="r"><span class="k">Buy at (premium)</span><span class="v hl">${rs(a.buy_at)}${a.fill ? `<div class="why">Groww fill ${rs(a.fill)}</div>` : ""}</span></div>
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
    const { cur, more } = pick(S);
    if (!cur) { box.hidden = true; shownKey = null; stopFlash(); return; }
    box.innerHTML = html(cur, S) + "";
    if (more > 0) box.querySelector(".card").insertAdjacentHTML("beforeend", `<div class="more">${more} more after this one</div>`);
    box.hidden = false;
    if (shownKey !== cur.k) {          // a NEW pop-up: sound + flashing tab title
      shownKey = cur.k; beep();
      titleFlash(cur.kind === "feed" ? "⚠ GROWW DATA STOPPED" : cur.kind === "exit" ? "🔔 EXIT " + cur.a.contract
        : (cur.a.side === "CE" ? "🟢 BUY CALL " : "🔴 BUY PUT ") + cur.a.contract);
    }
    box.querySelectorAll("[data-ack]").forEach((b) => b.onclick = () => {
      localStorage.setItem(ackKey(S, b.dataset.ack), "1"); box.hidden = true; shownKey = null; stopFlash(); window.tradePop(S);
    });
    box.querySelectorAll("[data-copy]").forEach((b) => b.onclick = async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = "Copied ✓"; } catch (e) { prompt("Copy the order:", b.dataset.copy); }
    });
  };
})();
