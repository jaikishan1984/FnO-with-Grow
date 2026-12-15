// User, 2026-12-11: NIFTY, BANK NIFTY, SENSEX and NATURAL GAS, each on its own desk with the same rules.
// 1) Keeps this page on its instrument: every same-site fetch, link and form carries ?i=<KEY> (the gateway routes by it).
// 2) Draws the instrument tabs on top of every page: price, change, open trade, today's P&L, LIVE, for all four at once.
(function () {
  const q = new URLSearchParams(location.search);
  const I = (q.get("i") || "NIFTY").toUpperCase();
  window.DESK_I = I;
  const add = (u) => {
    if (typeof u !== "string" || !u.startsWith("/") || u.startsWith("//") || /[?&]i=/.test(u)) return u;
    return u + (u.includes("?") ? "&" : "?") + "i=" + encodeURIComponent(I);
  };
  window.withI = add;
  const f0 = window.fetch.bind(window);
  window.fetch = (u, o) => f0(add(u), o);
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (a && !a.dataset.inst) a.setAttribute("href", add(a.getAttribute("href")));
  }, true);
  document.addEventListener("submit", (e) => {
    const f = e.target, act = f.getAttribute && f.getAttribute("action");
    if (act) f.setAttribute("action", add(act));
  }, true);

  const css = `
  .itabs{position:sticky;top:0;z-index:50;display:flex;gap:8px;padding:8px 12px;overflow-x:auto;background:rgba(0,0,0,.86);
    backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border-bottom:1px solid rgba(84,84,88,.45);scrollbar-width:none}
  .itabs::-webkit-scrollbar{display:none}
  .itab{flex:1 0 170px;max-width:300px;display:block;text-decoration:none;color:#f5f5f7;background:#1c1c1e;border-radius:14px;
    padding:7px 12px;border:1.5px solid transparent;font:13px/1.35 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
  .itab:hover{background:#2c2c2e}
  .ihome{flex:0 0 auto;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;text-decoration:none;
    color:#fff;background:#0a84ff;border-radius:14px;padding:6px 14px;font:600 20px/1 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
  .ihome span{font-size:11px;font-weight:600}.ihome:hover{background:#0071e3}
  .itab.on{border-color:#0a84ff;background:#13243a}
  .itab .r1{display:flex;align-items:baseline;gap:8px}
  .itab .nm{font-weight:700;letter-spacing:.01em}
  .itab .px{margin-left:auto;font-weight:600;font-variant-numeric:tabular-nums}
  .itab .ch{font-size:12px;font-variant-numeric:tabular-nums}
  .itab .r2{display:flex;gap:6px;align-items:center;color:#98989f;font-size:12px;margin-top:2px;white-space:nowrap;overflow:hidden}
  .itab .up{color:#30d158}.itab .dn{color:#ff453a}
  .itab .lv{background:#ff453a;color:#fff;border-radius:6px;padding:0 5px;font-weight:700;font-size:11px}
  .itab .tr{background:#0a84ff;color:#fff;border-radius:6px;padding:0 5px;font-weight:600;font-size:11px}
  .itab .sg{background:#ff9f0a;color:#000;border-radius:6px;padding:0 5px;font-weight:600;font-size:11px}
  .itab .pl{margin-left:auto;font-variant-numeric:tabular-nums}
  .itab .op{color:#30d158;font-weight:600}.itab .off{color:#8e8e93;font-weight:600}
  .itab.closed{opacity:.62}
  .ihours{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center;margin:8px 12px 0;padding:8px 12px;border-radius:12px;
    font:13px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#d1d1d6;background:#1c1c1e;border:1px solid #2c2c2e}
  .ihours.open{border-color:rgba(48,209,88,.55);background:rgba(48,209,88,.08)}
  .ihours.off{border-color:#3a3a3c;background:#151517}
  .ihours b{color:#f5f5f7}.ihours .st{font-weight:700}.ihours.open .st{color:#30d158}.ihours.off .st{color:#ff9f0a}
  .ihours small{color:#8e8e93}`;
  const fmt = (x, d = 2) => (x == null ? "—" : Number(x).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const here = () => location.pathname + location.search.replace(/([?&])i=[^&]*&?/, "$1").replace(/[?&]$/, "");

  function tab(x) {
    const d = x.key === "NATURALGAS" ? 2 : 0;
    const up = (x.chg || 0) >= 0;
    const st = [];
    if (x.down) st.push(x.starting ? "starting…" : "desk off");
    else if (!x.authorized) st.push(`${x.broker_label || "Groww"} not connected`);
    // user, 2026-12-11: each desk's trading state: stopped / paper / live
    const offh = x.session && x.session.can_trade === false && !x.live_on;   // off hours: no stopped/paper chip, nothing to do
    if (!x.down && !offh) st.push(x.kill ? `<span class="off">■ stopped</span>` : x.live_on ? `<span class="lv">LIVE</span>` : `<span class="tr" style="background:#3a3a3c">paper</span>`);
    if (x.open) st.push(`<span class="tr">${esc(x.open.side)} ${x.open.pnl_pts >= 0 ? "+" : ""}${fmt(x.open.pnl_pts, d ? 2 : 1)}</span>`);
    else if (x.signal && x.signal.status === "pending") st.push(`<span class="sg">signal</span>`);
    // user, 2026-12-11: open now / off hours by the exchange's own hours (Natural Gas trades till 23:55)
    const ses = x.session || {};
    if (x.account_warn) st.push(`<span class="lv" title="${esc(x.account_warn)}">${x.account_warn.includes("balance") ? "low balance" : "segment off"}</span>`);
    if (!x.down) st.push(ses.open ? `<span class="op">● open</span>` : ses.phase === "preopen" ? `<span class="op">● opens soon</span>` : `<span class="off">off hours</span>`);
    if (!x.down && x.authorized && !x.open && ses.open) st.push(x.market_open ? "watching" : "after desk hours");
    const pl = x.trades ? `<span class="pl ${x.pnl_inr >= 0 ? "up" : "dn"}">${x.trades} tr · ₹${fmt(x.pnl_inr, 0)}</span>` : "";
    const href = (location.pathname === "/live" ? "/" : here()).replace(/^$/, "/");
    return `<a class="itab${x.key === I ? " on" : ""}${x.session && !x.session.open ? " closed" : ""}" data-inst="1" href="${esc(href + (href.includes("?") ? "&" : "?") + "i=" + x.key)}">
      <div class="r1"><span class="nm">${esc(x.name)}</span><span class="px">${fmt(x.spot, d)}</span>
      <span class="ch ${up ? "up" : "dn"}">${x.chg_pct == null ? "" : (up ? "+" : "") + fmt(x.chg_pct, 2) + "%"}</span></div>
      <div class="r2">${st.join(" ")}${pl}</div></a>`;
  }

  async function draw() {
    let r;
    try { r = await f0("/api/overview"); if (!r.ok) return; r = await r.json(); } catch { return; }
    let bar = document.getElementById("itabs");
    if (!bar) {
      const s = document.createElement("style"); s.textContent = css; document.head.appendChild(s);
      bar = document.createElement("nav"); bar.id = "itabs"; bar.className = "itabs";
      document.body.insertBefore(bar, document.body.firstChild);
    }
    // user, 2026-12-11: only the desks chosen on the home page (plus the one open now), and a big Home button
    const sel = r.selected || [];
    const shown = (r.instruments || []).filter((x) => !sel.length || sel.includes(x.key) || x.key === I);
    bar.innerHTML = `<a class="ihome" data-inst="1" href="/home" title="Choose which desks to show">🏠<span>Choose desks</span></a>`
      + shown.map(tab).join("");
    // user, 2026-12-11: this desk's exchange hours and whether it can be traded right now, on top of every page
    const me = (r.instruments || []).find((x) => x.key === I);
    let hb = document.getElementById("ihours");
    if (!hb) { hb = document.createElement("div"); hb.id = "ihours"; bar.after(hb); }
    const ses = me && me.session;
    if (!ses) { hb.style.display = "none"; return; }
    hb.style.display = "";
    hb.className = "ihours " + (ses.open ? "open" : "off");
    hb.innerHTML = `<span><b>${esc(me.name)}</b> · ${esc(ses.exchange)} trading hours <b>${esc(ses.hours)}</b> IST, Mon–Fri</span>
      <span class="st">${ses.open ? "🟢" : "⚫"} ${esc(ses.status)}</span>
      ${me.account_warn ? `<span class="st" style="color:#ff453a">⚠ ${esc(me.account_warn)}</span>` : ""}
      <small>Desk: ${esc(ses.desk)}${ses.note ? " · " + esc(ses.note) : ""} · exchange holidays not checked</small>`;
  }
  const start = () => { draw(); setInterval(draw, 5000); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
