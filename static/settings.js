// ⚙ Settings pop-up (user, 2026-12-13): lot size, target and stop loss. GET/POST /api/settings write config/rules.yaml;
// the desk re-reads it every tick, so a saved change applies to the next trade without a restart.
(() => {
  const g = (id) => document.getElementById(id);
  const radio = (name) => (document.querySelector(`#setForm input[name=${name}]:checked`) || {}).value;
  const setRadio = (name, v) => { const r = document.querySelector(`#setForm input[name=${name}][value="${v}"]`); if (r) r.checked = true; };
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let C = null, timer = null;

  function sync() {   // grey out the lots box unless Fixed; capital line; trail box follows its checkbox
    g("sLots").disabled = radio("mode") !== "fixed";
    g("trPts").disabled = !g("trOn").checked;
    const cn = C && C.capital_now;
    g("sEx").textContent = radio("mode") !== "capital" || !cn ? "" :
      `Decided at each trade: ${cn.why.replace(/^capital /, "capital ")} at today's ATM premium ₹${C.sample_premium}` +
      (cn.lots === 0 ? " (trade skipped)" : "") + `. Capital = today's ${(C && C.broker_label) || "Groww"} balance (Live page check), else your guardrails capital.`;
  }

  function renderToday(t) {
    if (!t || !t.ready) { g("sToday").innerHTML = "Today's target: waiting for today's 5-min candles (from 9:15)."; return; }
    const cls = t.day.startsWith("TRENDY UP") ? "up" : t.day.startsWith("TRENDY DOWN") ? "down" : "flat";
    const side = (s, w) => `${w}: <b>${t.sides[s].kind === "trend" ? "chart target" : "fixed target"}</b>, ${e(t.sides[s].pick)}`;
    g("sToday").innerHTML =
      `<div>Today so far: <b class="${cls}">${e(t.day)}</b> · NIFTY ${t.net > 0 ? "+" : ""}${t.net} of a ${t.range}-pt range ` +
      `(${Math.round(t.eff * 100)}%)</div><div>A new CALL now gets → ${side("CE", "CALL")}</div>` +
      `<div>A new PUT now gets → ${side("PE", "PUT")}</div><div>Stop: ${e(t.sl)}</div>` +
      (t.open ? `<div class="mute">Open trade ${e(t.open.contract)}: target ₹${t.open.target}, stop ₹${t.open.stop}` +
                (t.open.why ? ` (${e(t.open.why)})` : "") + `. It keeps these.</div>` : "") +
      `<div class="mute">Changes through the day as the trend changes; each trade's target is fixed when it opens.</div>`;
  }

  function fill(c) {
    C = c;
    setRadio("mode", c.sizing.mode); g("sLots").value = c.sizing.lots;
    g("tNormal").value = c.target.normal; g("slVal").value = c.sl.value;
    g("trOn").checked = !!c.trailing.enabled; g("trPts").value = c.trailing.points;
    g("setShared").textContent = "Saved into config/rules.yaml. Used from the next trade, no restart.";
    g("setLive").hidden = !c.live_on;
    g("setLive").textContent = `⚡ Live is ON: real ${c.broker_label || "Groww"} orders will use this lot size, stop and target.`;
    renderToday(c.today); sync();
  }

  async function load(full) {
    const r = await fetch("/api/settings"); if (!r.ok) return;
    const c = await r.json();
    if (full) fill(c); else { C = { ...C, ...c, sizing: C.sizing }; renderToday(c.today); }
  }

  g("setBtn").onclick = async () => {
    g("setMsg").textContent = ""; g("setMsg").className = "mute";
    await load(true); g("setDlg").showModal();
    clearInterval(timer); timer = setInterval(() => load(false), 10000);   // the "today" picture follows the market
  };
  const close = () => { clearInterval(timer); g("setDlg").close(); };
  g("setClose").onclick = close;
  g("setDlg").addEventListener("close", () => clearInterval(timer));
  g("setForm").addEventListener("input", sync);
  g("setForm").addEventListener("change", sync);

  g("setSave").onclick = async () => {
    const body = {
      sizing: { mode: radio("mode"), lots: g("sLots").value },
      target: { normal: g("tNormal").value },
      sl: { value: g("slVal").value },
      trailing: { enabled: g("trOn").checked, points: g("trPts").value },
    };
    if (C && C.live_on && !confirm(`Live is ON. Real ${(C && C.broker_label) || "Groww"} orders will use these settings from the next trade. Save?`)) return;
    g("setMsg").textContent = "Saving…"; g("setMsg").className = "mute";
    const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { g("setMsg").textContent = "Not saved: " + (j.detail || r.status); g("setMsg").className = "err"; return; }
    fill({ ...C, ...j }); await load(false);
    g("setMsg").textContent = "✓ " + j.note; g("setMsg").className = "ok";
  };
})();
