"""Gateway (user, 2026-12-10): one address, up to 3 users, each with their OWN desk and their OWN Groww login.

    browser ──► gateway :8000 (login, Users page) ──► that user's desk 127.0.0.1:81xx (app.main, own data + Groww token)

- Login: username + password (app/users.py, app/server_mode.py). The gateway proxies every other request to the
  logged-in user's desk, adding a secret header only the gateway knows (DESK_GATEWAY_TOKEN), so desks can't be reached
  around the login.
- Each desk is the normal desk (app/main.py) started as a child process with its own DESK_DATA / DESK_SECRETS
  (app/paths.py). The admin's desk keeps the original data/ and .secrets/ (all history kept).
- The same rules (config/) for everyone; Stop trading is per desk. Paper trading only, as before.
- Groww login: on the Mac the gateway listens on Groww's localhost:52155 redirect and forwards it to /auth/callback,
  which lands on the desk of whoever is logged in in that browser. On the server it's the paste-back page, per desk.
- With no users yet it serves the original desk without a login, as before.
- Instruments (user, 2026-12-11): every user gets one desk per instrument in config/instruments.yaml (NIFTY, BANKNIFTY,
  SENSEX, NATURALGAS), same rules. NIFTY is the original desk (same port, same data); the others run on port + 10·n
  with data in <desk data>/inst/<KEY> and the user's Groww login shared. Requests carry ?i=<KEY> (static/inst.js adds
  it; else the page they came from, else NIFTY). /api/overview = one line per instrument for the tabs on every page.

Run: .venv/bin/uvicorn app.gateway:app --port 8000 (./run.sh does this).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from html import escape

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from urllib.parse import parse_qs, urlparse

from . import instrument, server_mode, users
from .paths import ROOT

INSTS = instrument.keys()   # NIFTY first

PORT = 8000
PIDS = ROOT / "data" / "desks.pid"
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "upgrade", "proxy-authorization", "proxy-authenticate",
       "trailer", "content-length", "content-encoding", "host", "cookie", "x-desk-token", "x-desk-user"}


class Desk:
    """One user's desk process for one instrument."""

    def __init__(self, name: str, port: int, data, secrets_dir, inst: str = "NIFTY"):
        self.name, self.port, self.data, self.secrets, self.inst = name, port, data, secrets_dir, inst
        self.token = secrets.token_hex(24)
        self.proc: subprocess.Popen | None = None
        self.stopping = False
        self.task: asyncio.Task | None = None

    async def run(self) -> None:
        delay = 2
        while not self.stopping:
            env = {**os.environ, "DESK_GATEWAY_TOKEN": self.token, "DESK_USER": self.name, "DESK_INSTRUMENT": self.inst}
            env.pop("DESK_PASSWORD", None)
            if self.data:
                env["DESK_DATA"], env["DESK_SECRETS"] = str(self.data), str(self.secrets)
                self.secrets.mkdir(parents=True, exist_ok=True, mode=0o700)
            t0 = time.time()
            # plain subprocess + a thread: works on macOS, Linux and Windows (any asyncio loop)
            self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                          "--port", str(self.port), "--log-level", "warning"], cwd=str(ROOT), env=env)
            _save_pids()
            await asyncio.to_thread(self.proc.wait)
            if self.stopping:
                break
            print(f"[gateway] {self.inst} desk of {self.name} stopped (code {self.proc.returncode}); restarting", flush=True)
            delay = 2 if time.time() - t0 > 60 else min(delay * 2, 60)
            await asyncio.sleep(delay)

    async def stop(self) -> None:
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                await asyncio.to_thread(self.proc.wait, 10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.task:
            self.task.cancel()


DESKS: dict[tuple[str, str], Desk] = {}   # (user, instrument) → desk
LEGACY: dict[str, Desk] = {}               # no users yet: the original desks, no login
client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5), follow_redirects=False)


def _save_pids() -> None:
    pids = [str(d.proc.pid) for d in [*DESKS.values(), *LEGACY.values()] if d and d.proc]
    PIDS.parent.mkdir(exist_ok=True)
    PIDS.write_text("\n".join(pids))


def _kill_leftovers() -> None:
    """Desks left running by a gateway that died without cleaning up would hold their ports."""
    if not PIDS.exists() or os.name == "nt":  # Windows: Ctrl-C in the window already stops the desks
        return
    for p in PIDS.read_text().split():
        with contextlib.suppress(Exception):
            cmd = os.popen(f"ps -p {int(p)} -o command=").read()
            if "app.main:app" in cmd:
                os.kill(int(p), signal.SIGTERM)
    time.sleep(1)


def _dirs(data, sec, inst: str):
    """NIFTY keeps the desk's own folders; another instrument gets <data>/inst/<KEY> and shares the Groww login."""
    if inst == "NIFTY":
        return data, sec
    return (data or ROOT / "data") / "inst" / inst, sec or ROOT / ".secrets"


async def sync_desks() -> None:
    """Start the desks (one per instrument) of every user, stop desks of removed users."""
    all_users = users.layout()
    if all_users and LEGACY:
        await asyncio.gather(*(d.stop() for d in LEGACY.values()))
        LEGACY.clear()
    if not all_users and not LEGACY:
        for n, k in enumerate(INSTS):
            data, sec = _dirs(None, None, k)
            d = LEGACY[k] = Desk("local", users.PORT_BASE + 10 * n, data, sec, k)
            d.task = asyncio.create_task(d.run())
    for key in list(DESKS):
        if key[0] not in all_users:
            await DESKS.pop(key).stop()
    for name, u in all_users.items():
        base_data, base_sec = users.desk_dirs(name, u)
        for n, k in enumerate(INSTS):
            if (name, k) not in DESKS:
                data, sec = _dirs(base_data, base_sec, k)
                d = DESKS[(name, k)] = Desk(name, u["port"] + 10 * n, data, sec, k)
                d.task = asyncio.create_task(d.run())


def _inst(request: Request) -> str:
    """Which instrument a request is for: ?i=, else the page it came from, else NIFTY."""
    for q in (request.url.query, urlparse(request.headers.get("referer", "")).query):
        k = (parse_qs(q).get("i") or [""])[0].upper()
        if k in INSTS:
            return k
    return INSTS[0]


def _desk(who: dict, inst: str) -> Desk | None:
    return LEGACY.get(inst) if not server_mode.auth_on() else DESKS.get((who["name"], inst))


async def callback_listener() -> None:
    """Mac only: Groww's allow-listed redirect (localhost:52155) → /auth/callback on the gateway → the user's desk."""
    import uvicorn
    from urllib.parse import urlparse
    from .groww_oauth import GROWW_CALLBACK

    cb = FastAPI()

    @cb.get(urlparse(GROWW_CALLBACK).path)
    async def _forward(request: Request):
        return RedirectResponse(f"http://localhost:{PORT}/auth/callback?{request.url.query}")

    servers = [uvicorn.Server(uvicorn.Config(cb, host=h, port=urlparse(GROWW_CALLBACK).port, log_level="warning"))
               for h in ("127.0.0.1", "::1")]
    for srv in servers:
        srv.install_signal_handlers = lambda: None
    await asyncio.gather(*(srv.serve() for srv in servers), return_exceptions=True)


@contextlib.asynccontextmanager
async def lifespan(_app):
    _kill_leftovers()
    await sync_desks()
    cb = asyncio.create_task(callback_listener() if not server_mode.ON else asyncio.sleep(0))
    nw = asyncio.create_task(news_loop())
    yield
    cb.cancel()
    nw.cancel()
    await asyncio.gather(*(d.stop() for d in [*DESKS.values(), *LEGACY.values()] if d))
    PIDS.unlink(missing_ok=True)


app = FastAPI(title="Nifty Options Desk gateway", lifespan=lifespan)
if server_mode.ON:  # hosted: compress JSON to stay inside the free data allowance
    from fastapi.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=1000)


def _who(request: Request) -> dict | None:
    if not server_mode.auth_on():
        return {"name": "local", "role": "admin"}
    who = server_mode.session_user(request.cookies.get(server_mode.COOKIE))
    if who:
        who["role"] = users.role(users.get(who["name"]))
        return who
    # the desk's own local tools (local_mcp on this machine): read-only, the admin's (original) desk
    if request.method == "GET" and secrets.compare_digest(request.headers.get("x-desk-token", ""), users.local_token()):
        root = next((x["name"] for x in users.listing() if x["root"]), None)
        return {"name": root, "role": "user"} if root else None
    return None


@app.get("/healthz")
def healthz():
    return {"ok": True, "desks": {f"{n}/{k}": bool(d.proc and d.proc.poll() is None) for (n, k), d in DESKS.items()}}


@app.get("/api/overview")
async def api_overview(request: Request):
    """User, 2026-12-11: every instrument at a glance (the tabs on top of each page) + the desks chosen on /home."""
    who = _who(request)
    if not who:
        return JSONResponse({"detail": "log in first"}, 401)
    return {"instruments": await _briefs(who), "selected": _selection(who) or list(INSTS)}


@app.get("/login", response_class=HTMLResponse)
def login_get():
    return server_mode.login_page() if server_mode.auth_on() else RedirectResponse("/")


@app.post("/login")
async def login_post(request: Request):
    return await server_mode.login_post(request) if server_mode.auth_on() else RedirectResponse("/", 303)


@app.get("/logout")
def logout():
    return server_mode.logout()


@app.get("/api/me")
def api_me(request: Request):
    who = _who(request)
    if not who:
        return JSONResponse({"detail": "log in first"}, 401)
    return {**who, "login": server_mode.auth_on(), "max_users": users.MAX_USERS}


# ── Users page (admin only) ──
def _users_page(me: str, msg: str = "", err: str = "") -> HTMLResponse:
    e = escape
    lst = users.listing()
    rows = "".join(
        f'<div class="u"><div><b>{e(x["name"])}</b><span>{"admin · " if x["role"] == "admin" else ""}own desk + own Groww'
        f'{" · you" if x["name"] == me else ""}</span></div>'
        f'<form method="post" action="/admin/users"><input type="hidden" name="action" value="passwd"><input type="hidden" name="username" value="{e(x["name"])}">'
        f'<input type="password" name="password" placeholder="new password" autocomplete="new-password"><button class="sm">Set</button></form>'
        + ("" if x["role"] == "admin" else
           f'<form method="post" action="/admin/users" onsubmit="return confirm(\'Remove {e(x["name"])}? Their login stops working; '
           f'their desk data is kept on disk.\')"><input type="hidden" name="action" value="delete">'
           f'<input type="hidden" name="username" value="{e(x["name"])}"><button class="sm red">Remove</button></form>')
        + "</div>" for x in lst)
    full = len(lst) >= users.MAX_USERS
    body = (f"<h1>Users</h1><p>Up to {users.MAX_USERS} people. Each one gets their <b>own desk</b>: they connect their "
            "<b>own Groww account</b>, and see only their own trades, P&amp;L and history. Everyone uses the same rules.</p>"
            + (f'<div class="ok">{e(msg)}</div>' if msg else "") + (f'<div class="err">{e(err)}</div>' if err else "")
            + rows
            + (f"<p>All {users.MAX_USERS} places are used.</p>" if full else
               '<h2>Add a user</h2><form method="post" action="/admin/users"><input type="hidden" name="action" value="add">'
               '<input name="username" placeholder="username" autocapitalize="none" autocomplete="off">'
               '<input type="password" name="password" placeholder="password (8+ characters)" autocomplete="new-password">'
               '<button>Add user</button></form>')
            + '<a class="btn alt" href="/">Back to my desk</a>')
    extra = ("<style>.u{background:#2c2c2e;border-radius:14px;padding:10px 12px;margin:8px 0}.u>div b{font-size:16px}"
             ".u>div span{color:#98989f;font-size:12px;margin-left:8px}.u form{display:flex;gap:8px;align-items:center;margin:6px 0 0}"
             ".u input{margin:0;padding:8px 10px;background:#3a3a3c}button.sm{width:auto;margin:0;padding:8px 14px}"
             "button.red{background:#ff453a}h2{font-size:17px;margin:18px 0 4px}.ok{color:#30d158;font-size:14px}</style>")
    return HTMLResponse(server_mode.PAGE.format(title="Users", body=extra + body), 400 if err else 200)


def _admin(request: Request):
    who = _who(request)
    if not who:
        return None, RedirectResponse("/login", 303)
    if who["role"] != "admin":
        return None, JSONResponse({"detail": "only the desk admin can do this"}, 403)
    return who, None


@app.get("/admin/users", response_class=HTMLResponse)
def admin_users(request: Request):
    who, deny = _admin(request)
    return deny or _users_page(who["name"])


@app.post("/admin/users", response_class=HTMLResponse)
async def admin_users_post(request: Request):
    who, deny = _admin(request)
    if deny:
        return deny
    me = who["name"]
    f = await server_mode.form(request)
    act, name, pw = f.get("action"), str(f.get("username", "")).strip(), str(f.get("password", ""))
    if act in ("add", "passwd"):
        if not users.any_users():
            return _users_page(me, err="Create your own admin login first (Terminal: .venv/bin/python -m app.users add --admin).")
        if act == "add" and users.get(name):
            return _users_page(me, err="That username exists.")
        if act == "passwd" and not users.get(name):
            return _users_page(me, err="No such user.")
        err = users.check_new(name, pw) or users.set_user(name, pw, "user" if act == "add" else None)
        if err:
            return _users_page(me, err=err)
        await sync_desks()
        if act == "add":
            return _users_page(me, msg=f"Added {name}. Their desk is starting. Give them the username and password yourself; "
                                       "they log in and click Connect Groww with their own Groww account.")
        return _users_page(me, msg=f"Password changed for {name}" + (": log in again." if name == me else "."))
    if act == "delete":
        err = users.delete(name)
        if not err:
            await sync_desks()
        return _users_page(me, msg="" if err else f"Removed {name}.", err=err or "")
    return _users_page(me, err="Unknown action.")


# ── static files: through the desk once logged in (so each instrument's pages say its name), else plain ──
@app.get("/static/{fp:path}")
async def static_files(fp: str, request: Request):
    if _who(request):
        return await proxy("static/" + fp, request)
    f = (ROOT / "static" / fp).resolve()
    if not f.is_file() or (ROOT / "static").resolve() not in f.parents:
        return JSONResponse({"detail": "not found"}, 404)
    return FileResponse(f)


# ── everything else: the logged-in user's own desk ──
# ── user, 2026-12-11: "Choose your desks" home page; only the chosen desks show as tabs ────────────────────────────
SELECT_FILE = ROOT / "data" / "desk_select.json"


def _today() -> str:
    from datetime import datetime
    from .indicators import IST
    return datetime.now(IST).date().isoformat()


def _selection(who: dict) -> list[str] | None:
    """The desks this user chose today (None = not chosen yet today: the home page asks)."""
    try:
        d = json.loads(SELECT_FILE.read_text()).get(who["name"] or "local") or {}
    except (OSError, ValueError):
        return None
    keys = [k for k in d.get("keys", []) if k in INSTS]
    return keys if keys and d.get("date") == _today() else None


def _save_selection(who: dict, keys: list[str]) -> None:
    try:
        d = json.loads(SELECT_FILE.read_text())
    except (OSError, ValueError):
        d = {}
    d[who["name"] or "local"] = {"keys": keys, "date": _today()}
    SELECT_FILE.write_text(json.dumps(d))


async def _briefs(who: dict) -> list[dict]:
    async def one(k: str) -> dict:
        d = _desk(who, k)
        base = {"key": k, "name": instrument.ALL[k]["name"]}
        if not d:
            return {**base, "down": True}
        try:
            r = await client.get(f"http://127.0.0.1:{d.port}/api/brief", timeout=3,
                                 headers={"x-desk-token": d.token, "x-desk-user": who["name"] or ""})
            return {**base, **r.json()} if r.status_code == 200 else {**base, "down": True}
        except (httpx.HTTPError, ValueError):
            return {**base, "down": True, "starting": True}
    return list(await asyncio.gather(*(one(k) for k in INSTS)))


# user, 2026-12-11: no pictures or music on the home page; text only. One thought a day (original lines, rotate by date).
# user, 2026-12-11: thoughts run by themselves in a carousel (no button), each with its own picture (emoji scene, no files).
# (picture, tag, thought, two gradient colours). Original lines: motivation + respect for the risk.
QUOTES = [
    ("🌅", "A new day", "Today is a fresh chart. Yesterday's loss doesn't decide today: your rules do. Begin again, with a clear mind.",
     "#ff9f0a", "#ff375f"),
    ("🏔️", "Your dream", "Your dream is worth fighting for. Don't give up on it after one red day: the people who reach the top "
     "are the ones who kept climbing.", "#5e5ce6", "#0a84ff"),
    ("🛡️", "Respect the risk", "F&O is risky, and that's exactly why the stop exists. Protect your capital first; "
     "a trader who survives today gets to win tomorrow.", "#ff453a", "#bf5af2"),
    ("🌱", "Small steps, big future", "Small, steady gains compound into big dreams. One disciplined trade a day "
     "builds the career you want.", "#30d158", "#64d2ff"),
    ("🧭", "Follow your plan", "Fear and greed shout; your plan speaks quietly. Listen to the plan, and the market "
     "can't push you around.", "#64d2ff", "#30d158"),
    ("🔥", "Today I will win", "I am ready. I trade my setups, keep my stops, and walk away proud. Follow your dreams: "
     "without them there's nowhere worth going.", "#ffd60a", "#ff9f0a"),
]


# Market closed (night, early morning, weekend): rest, learn, prepare.
QUOTES_REST = [
    ("🌄", "Early riser", "You're up before the market. That hunger is your edge: pair it with patience, and nothing can stop you.",
     "#ff9f0a", "#5e5ce6"),
    ("🌙", "Rest is strategy", "The market is closed, and that's a gift. Rest your mind; a fresh mind reads the chart better tomorrow.",
     "#5e5ce6", "#0a84ff"),
    ("📚", "Learn while it's quiet", "Champions train when no one is watching. Read your journal, study one chart, and walk in "
     "tomorrow sharper.", "#64d2ff", "#5e5ce6"),
    ("🛡️", "Plan the risk tonight", "F&O is risky. Decide your stop and size now, calmly; that plan protects you in the heat "
     "of the morning.", "#ff453a", "#bf5af2"),
    ("🏔️", "Your dream", "Your dream is worth getting up for. Keep climbing, one disciplined day at a time: the top is "
     "reached by those who don't quit.", "#30d158", "#0a84ff"),
]
QUOTES_WEEKEND = [
    ("🏖️", "Have a great weekend", "Enjoy it fully. Your dream doesn't need you exhausted, it needs you consistent. See you Monday.",
     "#64d2ff", "#30d158"),
    ("📚", "Weekend learning", "Look back at the week's trades: what worked, what didn't. One lesson learned now is worth ten trades "
     "next week.", "#5e5ce6", "#64d2ff"),
] + QUOTES_REST[1:]
# NSE/BSE closed, MCX (Natural Gas) open: commodity time.
QUOTES_MCX = [
    ("🛢️", "Commodity time", "NSE is done for the day, MCX is alive. Natural gas moves with weather, storage and world demand: "
     "respect its speed, small size, firm stops.", "#ff9f0a", "#ff453a"),
    ("🥇", "Gold teaches patience", "Gold has rewarded patient people for centuries. Bring that same patience to every "
     "trade tonight.", "#ffd60a", "#ff9f0a"),
    ("🌍", "One world market", "Commodities trade on world news. Stay curious, keep learning, and let your rules, not the "
     "headlines, decide the trade.", "#64d2ff", "#0a84ff"),
    ("🚀", "Your future in commodities", "India's commodity market keeps growing. Learn it deeply, and you build a skill "
     "that can carry your career for life.", "#30d158", "#64d2ff"),
    ("🌙", "Evening discipline", "Late sessions test focus. If you're tired, stop: the best trade tonight might be no trade.",
     "#5e5ce6", "#bf5af2"),
]

# user, 2026-12-11: latest commodity headlines while MCX is the only market open. Display only (reading), never used by the
# desk's rules or signals. Google News RSS, refreshed every 30 min in the background; nothing about the user is sent.
NEWS_TOPICS = [("🛢️", "Natural gas", "natural gas prices MCX OR Henry Hub"), ("🥇", "Gold", "gold price India"), ("🥈", "Silver", "silver price India")]
NEWS: dict = {"at": 0.0, "items": {}}
TIP_WORDS = ("buy", "sell", "stock to", "stocks to", "(nyse", "(nasdaq", "(otc", "target price", "should you", "invest in")


async def news_loop():
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    while True:
        out = {}
        try:
            async with httpx.AsyncClient(timeout=8, headers={"User-Agent": "options-desk/1.0"}, follow_redirects=True) as c:
                for _, label, q in NEWS_TOPICS:
                    r = await c.get("https://news.google.com/rss/search", params={"q": f"{q} when:2d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
                    rows = []
                    for it in ET.fromstring(r.content).iter("item"):
                        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                        src = (it.findtext("source") or "").strip()
                        if src and title.endswith(" - " + src):
                            title = title[: -len(src) - 3]
                        try:
                            ts = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
                        except (TypeError, ValueError):
                            ts = 0
                        if any(w in title.lower() for w in TIP_WORDS):   # stock tips / buy-sell calls are not news
                            continue
                        if title and link.startswith("https://"):
                            rows.append({"title": title, "link": link, "src": src, "ts": ts})
                    out[label] = sorted(rows, key=lambda x: -x["ts"])[:3]
            if any(out.values()):
                NEWS.update(at=time.time(), items=out)
        except Exception:
            pass
        await asyncio.sleep(1800)


def _ago(ts: float) -> str:
    m = int((time.time() - ts) // 60)
    return "" if not ts else f"{m} min ago" if m < 60 else f"{m // 60} h ago" if m < 1440 else f"{m // 1440} d ago"


def _news_html() -> str:
    cols = []
    for icon, label, _ in NEWS_TOPICS:
        rows = NEWS["items"].get(label) or []
        li = "".join(f'''<a class="nw" href="{escape(x["link"])}" target="_blank" rel="noopener noreferrer">{escape(x["title"])}
          <span>{escape(x["src"])}{" · " + _ago(x["ts"]) if x["ts"] else ""}</span></a>''' for x in rows) or '<div class="nw none">No fresh headlines right now.</div>'
        cols.append(f'<div class="ncol"><div class="nh">{icon} {label}</div>{li}</div>')
    return f'''<h2>🗞️ Commodity news</h2><p class="sub">Latest headlines on natural gas, gold and silver, for reading only: the desk
never trades on news. From Google News, refreshed every 30 minutes.</p><div class="news">{"".join(cols)}</div>'''


def _phase(items: list[dict], n) -> dict:
    """What the market is doing right now, across this user's desks: open / mcx (commodity only) / preopen / closed."""
    ses = [(x, x.get("session") or {}) for x in items]
    opn = [x for x, s in ses if s.get("open")]
    pre = [(x, s) for x, s in ses if s.get("phase") == "preopen"]
    nse = [x for x in opn if "MCX" not in ((x.get("session") or {}).get("exchange") or "")]
    closed = [(x, s) for x, s in ses if not s.get("open")]
    weekend = bool(ses) and all(s.get("weekend") for _, s in ses if not s.get("open")) and not opn
    nxt = min((s.get("opens_ts") or 9e18 for _, s in closed), default=None)
    mode = "open" if nse else "mcx" if opn else "preopen" if pre else "closed"
    return {"mode": mode, "open": opn, "pre": pre, "closed": closed, "weekend": weekend, "next_ts": nxt}


def _status_html(ph: dict) -> str:
    """The big line under the greeting: what can be done right now."""
    def opens(lst):   # one line per exchange: opens …, buttons from …
        seen, out = set(), []
        for x, s in lst:
            if s.get("exchange") in seen:
                continue
            seen.add(s.get("exchange"))
            names = ", ".join(escape(y["name"]) for y, t in lst if t.get("exchange") == s.get("exchange"))
            out.append(f'<li><b>{escape(s.get("exchange") or "")}</b> ({names}) opens <b>{escape(s.get("opens_label") or "")}</b>'
                       f' · Start trading from {escape(s.get("unlock_label") or "")}</li>')
        return "".join(out)
    cd = (f'<div class="cd">Next market opens in <b id="cd" data-t="{ph["next_ts"]:.0f}">…</b></div>' if ph["next_ts"] and ph["next_ts"] < 9e17 else "")
    if ph["mode"] == "closed":
        if ph["weekend"]:
            head, sub, ic = "Markets are closed for the weekend", "Nothing to trade, nothing to start or stop. Have a great weekend and good learning. See you on Monday 👍", "🏖️"
        else:
            head, sub, ic = "No desk is open right now", "Nothing to trade, nothing to start or stop yet. Rest, prepare your plan, and come back fresh 👍", "🌙"
        return f'<section class="status s-closed"><div class="si">{ic}</div><div><h3>{head}</h3><p>{sub}</p><ul>{opens(ph["closed"])}</ul>{cd}</div></section>'
    if ph["pre"] and ph["mode"] in ("open", "mcx"):   # e.g. 9:00–9:15: MCX open, NSE/BSE about to open
        rest = dict(ph, mode="preopen", next_ts=min(t.get("opens_ts") or 9e18 for _, t in ph["pre"]))
        return _status_html(rest) + _status_html(dict(ph, pre=[]))
    if ph["mode"] == "preopen":
        names = ", ".join(escape(x["name"]) for x, _ in ph["pre"])
        s = ph["pre"][0][1]
        return (f'<section class="status s-pre"><div class="si">⏰</div><div><h3>Get ready: {names} opens at {escape((s.get("opens_label") or "").split(" ", 1)[-1])}</h3>'
                f'<p>Trading buttons are on now. Open your desk, check Groww is connected, and wait for your setup.</p>{cd}</div></section>')
    on = ", ".join(f'{escape(x["name"])} (till {escape((x.get("session") or {}).get("closes_label") or "")})' for x in ph["open"])
    if ph["mode"] == "mcx":
        return (f'<section class="status s-mcx"><div class="si">🛢️</div><div><h3>Commodity time</h3><p>NSE and BSE are closed for today; '
                f'<b>{on}</b> is open on MCX. The other desks have nothing to start or stop until they open.</p><ul>{opens(ph["closed"])}</ul></div></section>')
    return (f'<section class="status s-open"><div class="si">🟢</div><div><h3>Markets open</h3><p><b>{on}</b>. Trade your rules; '
            f'one trade at a time.</p>{"<ul>" + opens(ph["closed"]) + "</ul>" if ph["closed"] else ""}</div></section>')


def _hero(hello: str, name: str, n, ph: dict | None = None) -> str:
    """Apple-style hero: date, greeting, then an auto-sliding carousel of thoughts (one every 6 s, dots, pause on hover).
    The thoughts follow the market (user, 2026-12-11): open → trading, MCX only → commodities, closed → rest/learn, weekend."""
    who = f', <span class="nm">{escape(name)}</span>' if name else ""
    mode = (ph or {}).get("mode", "open")
    qs = QUOTES_MCX if mode == "mcx" else (QUOTES_WEEKEND if (ph or {}).get("weekend") else QUOTES_REST) if mode == "closed" else QUOTES
    lead = {"mcx": "Equity desks are done for today, commodities are live. Stay sharp, keep it small, and finish strong.",
            "closed": ("Markets are resting, so can you. Recharge, learn, and come back hungry on Monday."
                       if (ph or {}).get("weekend") else "No market is open yet. Use this quiet time to prepare: today can be your day."),
            }.get(mode, "Today is your day. Trade your rules, respect the risk, and finish the day proud of how you played it.")
    QUOTES_SHOWN = qs
    slides = "".join(
        f'''<div class="slide" style="--c1:{c1};--c2:{c2}"><div class="art"><span class="orb o1"></span><span class="orb o2"></span>
        <span class="emo">{e}</span></div><div class="qt"><div class="qtag">{escape(t)}</div><blockquote>“{escape(q)}”</blockquote></div></div>'''
        for e, t, q, c1, c2 in QUOTES_SHOWN)
    dots = "".join(f'<button type="button" aria-label="Thought {k + 1}"></button>' for k in range(len(QUOTES_SHOWN)))
    return f"""<section class="hero">
  <div class="glow g1"></div><div class="glow g2"></div>
  <div class="date">{n:%A, %-d %B %Y · %H:%M} IST</div>
  <h1>{hello}{who}.</h1>
  <p class="lead">{lead}</p>
  <div class="car" id="car"><div class="track" id="track">{slides}</div>
    <div class="dots" id="dots">{dots}</div><div class="bar"><span id="bar"></span></div></div>
</section>
<div class="pledge"><div class="pt">My promise for today</div>
<div class="tags"><span>✅ Only my tested setups</span><span>🛑 A stop on every trade</span><span>1️⃣ One trade at a time</span>
<span>⏰ No entries after the last-entry time</span><span>🧘 No revenge trades</span><span>📓 Review every trade</span></div></div>
<script>(function(){{const N={len(QUOTES_SHOWN)},T=6000,tr=document.getElementById('track'),ds=[...document.querySelectorAll('#dots button')],
bar=document.getElementById('bar'),car=document.getElementById('car');let i={n.timetuple().tm_yday % len(QUOTES_SHOWN)},t0=Date.now(),held=0,pause=false;
function go(k){{i=(k+N)%N;tr.style.transform='translateX('+(-100*i)+'%)';ds.forEach((d,j)=>d.classList.toggle('on',j===i));t0=Date.now();held=0;}}
ds.forEach((d,j)=>d.onclick=()=>go(j));car.onmouseenter=()=>{{pause=true;held=Date.now()-t0;}};car.onmouseleave=()=>{{pause=false;t0=Date.now()-held;}};
let x0=null;car.addEventListener('touchstart',e=>x0=e.touches[0].clientX,{{passive:true}});
car.addEventListener('touchend',e=>{{if(x0===null)return;const dx=e.changedTouches[0].clientX-x0;if(Math.abs(dx)>40)go(i+(dx<0?1:-1));x0=null;}});
function tick(){{const el=pause?held:Date.now()-t0;bar.style.width=Math.min(100,el/T*100)+'%';if(!pause&&el>=T)go(i+1);requestAnimationFrame(tick);}}
tr.style.transition='none';go(i);requestAnimationFrame(()=>{{tr.style.transition='';}});tick();
window.addEventListener('DOMContentLoaded',()=>{{const cd=document.getElementById('cd');if(cd){{const f=()=>{{let s=Math.max(0,Math.round(+cd.dataset.t-Date.now()/1000));if(!s){{location.reload();return;}}
const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);cd.textContent=(d?d+'d ':'')+(d||h?h+'h ':'')+m+'m '+(d?'':String(s%60).padStart(2,'0')+'s');}};f();setInterval(f,1000);}}}});}})();</script>"""


def _home_page(items: list[dict], chosen: list[str] | None, who: dict | None = None, err: str = "") -> HTMLResponse:
    """User, 2026-12-11: localhost:8000 opens HERE: a greeting, the thought of the day, the risk in SEBI's numbers, and the desks to
    choose for today (checkboxes). Only the chosen desks show as tabs afterwards."""
    from datetime import datetime
    from .indicators import IST
    n = datetime.now(IST)
    hello = ("Still up" if n.hour < 4 else "Good morning, early riser" if n.hour < 7 else "Good morning" if n.hour < 12
             else "Good afternoon" if n.hour < 17 else "Good evening")
    ph = _phase(items, n)
    name = (who or {}).get("name") or ""
    name = "" if name in ("local", "None") else name
    cards = []
    for x in items:
        ses = x.get("session") or {}
        is_open = bool(ses.get("open"))
        tick = (x["key"] in chosen) if chosen else is_open   # first visit of the day: the markets open now are ticked
        state = (("stopped", "■ Trading stopped") if x.get("kill") else ("live", "🔴 LIVE trading") if x.get("live_on")
                 else ("paper", "📝 Paper trading")) if not x.get("down") else ("paper", "Desk starting…")
        if ses.get("can_trade") is False and not x.get("live_on") and not x.get("down"):   # off hours: nothing to start/stop
            state = ("rest", f"💤 Off hours · trading from {ses.get('unlock_label', '')}")
        px = x.get("spot")
        chg = x.get("chg_pct")
        price = (f'<span class="px">{px:,.2f}</span><span class="{"up" if (chg or 0) >= 0 else "dn"}">{chg:+.2f}%</span>'
                 if isinstance(px, (int, float)) and chg is not None else "")
        warn = ('<div class="warn">Keeps trading LIVE in the background even if you don\'t choose it.</div>'
                if x.get("live_on") and not x.get("kill") else "")
        cards.append(f"""<label class="card {'open' if is_open else 'off'}">
          <input type="checkbox" name="d" value="{x['key']}" {'checked' if tick else ''}>
          <span class="tick">✓</span>
          <div class="nm">{escape(x['name'])}</div><div class="price">{price}</div>
          <div class="mk {'open' if is_open else 'off'}">{'🟢 Open now' if is_open else '⏰ Opens soon' if ses.get('phase') == 'preopen' else '⚫ Off hours'}</div>
          <div class="hr">{escape(ses.get('exchange') or '')} · {escape(ses.get('hours') or '')}</div>
          {'' if is_open else f'<div class="hr">{escape((ses.get("status") or "").replace("Off hours · not available to trade now · ", ""))}</div>'}
          <div class="ds {state[0]}">{escape(state[1])}</div>{warn}</label>""")
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Options Desk · Choose your desks</title><style>
*{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(1200px 600px at 15% -10%,#0f2a18 0,transparent 60%),
radial-gradient(1000px 600px at 95% 0,#2a0f0f 0,transparent 55%),#000;color:#f5f5f7;
font:16px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI","Helvetica Neue",sans-serif;min-height:100vh}}
.wrap{{max-width:1040px;margin:0 auto;padding:28px 18px 40px}}
.hero{{position:relative;overflow:hidden;border-radius:32px;padding:44px 40px 36px;
background:linear-gradient(160deg,#16161a 0%,#0c0c0e 100%);border:1px solid #232326}}
.glow{{position:absolute;border-radius:50%;filter:blur(80px);opacity:.55;pointer-events:none}}
.g1{{width:420px;height:420px;left:-120px;top:-160px;background:#1f7a3f}} .g2{{width:380px;height:380px;right:-120px;bottom:-200px;background:#8a6a12}}
.hero>*:not(.glow){{position:relative}}
.hero .date{{color:#8e8e93;font-size:13px;font-weight:600;letter-spacing:.08em;text-transform:uppercase}}
.hero h1{{margin:8px 0 12px;font-size:clamp(38px,6vw,64px);line-height:1.02;letter-spacing:-.04em;font-weight:700}}
.hero h1 .nm{{background:linear-gradient(90deg,#ffd60a,#30d158);-webkit-background-clip:text;background-clip:text;color:transparent}}
.lead{{margin:0 0 26px;color:#d1d1d6;font-size:19px;line-height:1.45;max-width:640px}}
.car{{position:relative;overflow:hidden;border-radius:26px;background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.1);
backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}}
.track{{display:flex;transition:transform .8s cubic-bezier(.65,0,.35,1)}}
.slide{{flex:0 0 100%;display:grid;grid-template-columns:200px 1fr;gap:26px;align-items:center;padding:24px 28px 40px}}
.art{{position:relative;height:170px;border-radius:22px;overflow:hidden;display:grid;place-items:center;
background:linear-gradient(135deg,var(--c1),var(--c2));box-shadow:0 12px 40px -12px var(--c1)}}
.orb{{position:absolute;border-radius:50%;background:rgba(255,255,255,.22)}} .o1{{width:120px;height:120px;top:-40px;right:-30px}}
.o2{{width:80px;height:80px;bottom:-30px;left:-20px;background:rgba(0,0,0,.15)}}
.emo{{position:relative;font-size:84px;filter:drop-shadow(0 8px 14px rgba(0,0,0,.35))}}
.slide .emo{{animation:float 6s ease-in-out infinite}} @keyframes float{{50%{{transform:translateY(-8px) scale(1.04)}}}}
.qtag{{font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--c1)}}
.qt blockquote{{margin:8px 0 0;font-size:clamp(20px,2.6vw,28px);line-height:1.3;letter-spacing:-.02em;font-weight:600}}
.dots{{position:absolute;left:0;right:0;bottom:14px;display:flex;justify-content:center;gap:8px}}
.dots button{{width:8px;height:8px;border-radius:99px;border:0;padding:0;background:rgba(255,255,255,.3);cursor:pointer;transition:.3s}}
.dots button.on{{width:24px;background:#fff}}
.bar{{position:absolute;left:0;right:0;bottom:0;height:3px;background:rgba(255,255,255,.06)}} .bar span{{display:block;height:100%;width:0;
background:linear-gradient(90deg,#ffd60a,#30d158)}}
.pledge{{margin:18px 0 4px;text-align:center}} .pt{{color:#8e8e93;font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin-bottom:8px}}
.tags{{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}}
.tags span{{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:999px;padding:7px 14px;font-size:13px;color:#e5e5ea}}
h2{{font-size:20px;margin:30px 0 4px}} .sub{{color:#8e8e93;font-size:14px;margin:0 0 12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}}
.card{{position:relative;display:block;background:#1c1c1e;border:2px solid #2c2c2e;border-radius:20px;padding:16px 16px 14px;cursor:pointer;transition:.15s}}
.card:hover{{border-color:#48484a;transform:translateY(-1px)}}
.card input{{position:absolute;opacity:0}} .card .tick{{position:absolute;top:14px;right:14px;width:26px;height:26px;border-radius:50%;
border:2px solid #48484a;display:grid;place-items:center;font-weight:800;color:transparent;font-size:14px}}
.card:has(input:checked){{border-color:#0a84ff;background:linear-gradient(180deg,#13243a,#0f1b2b)}}
.card:has(input:checked) .tick{{background:#0a84ff;border-color:#0a84ff;color:#fff}}
.card .nm{{font-size:19px;font-weight:700;padding-right:34px}} .price{{margin:2px 0 8px;font-variant-numeric:tabular-nums}}
.price .px{{font-weight:600;margin-right:8px}} .up{{color:#30d158}} .dn{{color:#ff453a}}
.mk{{font-weight:700;font-size:14px}} .mk.open{{color:#30d158}} .mk.off{{color:#8e8e93}}
.hr{{color:#98989f;font-size:13px}} .ds{{display:inline-block;margin-top:10px;font-size:12px;font-weight:700;border-radius:8px;padding:3px 8px}}
.ds.paper{{background:#2c2c2e;color:#d1d1d6}} .ds.live{{background:#ff453a;color:#fff}} .ds.stopped{{background:#3a1a18;color:#ff6961}}
.warn{{color:#ff9f0a;font-size:12px;margin-top:6px}}
.go{{display:block;width:100%;margin:16px 0 0;padding:15px;border:0;border-radius:16px;font:inherit;font-size:17px;font-weight:700;color:#fff;cursor:pointer;
background:linear-gradient(90deg,#0a84ff,#30d158)}} .go:hover{{filter:brightness(1.08)}}
.err{{color:#ff453a;font-weight:600;margin:8px 0}}
.risk{{margin-top:26px;display:grid;grid-template-columns:1.3fr 1fr;gap:12px}}
.box{{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:20px;padding:16px 18px}}
.box h3{{margin:0 0 8px;font-size:16px}} .stat{{display:flex;gap:12px;flex-wrap:wrap;margin:6px 0 10px}}
.stat div{{flex:1;min-width:120px;background:#2a1414;border-radius:14px;padding:10px 12px}}
.stat b{{display:block;font-size:24px;color:#ff6961;letter-spacing:-.02em}} .stat span{{font-size:12px;color:#c7c7cc}}
.box p,.box li{{color:#c7c7cc;font-size:14px}} .box ul{{margin:0;padding-left:18px}} .box li{{margin:4px 0}}
.src{{font-size:11px;color:#8e8e93}} .foot{{text-align:center;color:#636366;font-size:12px;margin-top:22px}}
.foot a{{color:#8e8e93}}
.status{{display:flex;gap:18px;align-items:flex-start;margin:18px 0 0;padding:20px 24px;border-radius:24px;border:1px solid #2c2c2e;background:#141416}}
.status .si{{font-size:44px;line-height:1}} .status h3{{margin:2px 0 4px;font-size:22px;letter-spacing:-.02em}}
.status p{{margin:0;color:#c7c7cc}} .status ul{{margin:10px 0 0;padding-left:18px;color:#c7c7cc;font-size:14px}} .status li{{margin:3px 0}}
.s-closed{{background:linear-gradient(135deg,#17172b,#101014)}} .s-mcx{{background:linear-gradient(135deg,#2b1d0c,#141010);border-color:#5a3d12}}
.s-pre{{background:linear-gradient(135deg,#2b260c,#121210);border-color:#6b5a12}} .s-open{{background:linear-gradient(135deg,#0d2416,#101211);border-color:#1f5a33}}
.cd{{margin-top:10px;font-size:15px;color:#d1d1d6}} .cd b{{font-variant-numeric:tabular-nums;color:#ffd60a;font-size:18px}}
.ds.rest{{background:#2c2c2e;color:#aeaeb2}}
.news{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}} .ncol{{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:20px;padding:14px 16px}}
.nh{{font-weight:700;font-size:16px;margin-bottom:6px}} .nw{{display:block;color:#f5f5f7;text-decoration:none;font-size:14px;line-height:1.35;
padding:8px 0;border-top:1px solid #2c2c2e}} .nw:hover{{color:#64d2ff}} .nw span{{display:block;color:#8e8e93;font-size:12px;margin-top:2px}}
.nw.none{{color:#8e8e93}}
@media(max-width:720px){{.news{{grid-template-columns:1fr}}}}
@media(max-width:720px){{.hero{{padding:30px 20px 24px}}.slide{{grid-template-columns:1fr;gap:16px;padding:18px 18px 40px}}.art{{height:130px}}.risk{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
{_hero(hello, name, n, ph)}
{_status_html(ph)}
<h2>Which desks do you want to trade today?</h2>
<p class="sub">Tick one or more. Only these show on screen; change it any time with the 🏠 Choose desks button.</p>
{f'<div class="err">{escape(err)}</div>' if err else ''}
<form method="post" action="/home"><div class="grid">{''.join(cards)}</div>
<button class="go">Open selected desks →</button></form>
{_news_html() if ph["mode"] == "mcx" else ""}
<section class="risk">
  <div class="box"><h3>⚠️ F&amp;O is high risk: SEBI's own numbers</h3>
  <div class="stat"><div><b>87.7%</b><span>of individual F&amp;O traders lost money in FY 2025–26</span></div>
  <div><b>₹91,685 cr</b><span>their combined net loss that year</span></div>
  <div><b>≈ ₹1.17 lakh</b><span>average loss per trader</span></div></div>
  <p>In FY 2024–25 it was 91%. Options can lose most of their value within minutes; charges and taxes add up on every trade.</p>
  <div class="src">Source: SEBI studies on individual traders in equity derivatives (FY25 published Jul 2025, FY26 Nov 2026).</div></div>
  <div class="box"><h3>💡 The few who last</h3><ul>
  <li>Trade a written plan, never a feeling.</li><li>Risk a small, fixed amount per trade.</li>
  <li>Accept losses as the cost of business: every stop is kept.</li><li>Stop for the day after the plan says so.</li>
  <li>Review every trade in the journal.</li></ul>
  <p class="src">Rules don't guarantee profit; they keep losses small enough to stay in the game.</p></div>
</section>
<div class="foot">Options Desk · signals from your own rules on Groww data · not investment advice · <a href="/logout">Log out</a></div>
</div></body></html>"""
    return HTMLResponse(page, 400 if err else 200)


@app.get("/home", response_class=HTMLResponse)
async def home_get(request: Request):
    who = _who(request)
    if not who:
        return RedirectResponse("/login", 303)
    return _home_page(await _briefs(who), _selection(who), who)


@app.post("/home", response_class=HTMLResponse)
async def home_post(request: Request):
    who = _who(request)
    if not who:
        return RedirectResponse("/login", 303)
    raw = parse_qs((await request.body()).decode("utf-8", "replace")).get("d", [])   # every ticked box
    keys = [k for k in INSTS if k in raw]
    if not keys:
        return _home_page(await _briefs(who), None, who, "Tick at least one desk.")
    _save_selection(who, keys)
    return RedirectResponse(f"/?i={keys[0]}", 303)


@app.get("/")
async def root(request: Request):
    who = _who(request)
    if who and "i" not in parse_qs(request.url.query):
        # user, 2026-12-11: localhost:8000 always opens the home page (choose your desks), never a desk directly
        return _home_page(await _briefs(who), _selection(who), who)
    return await proxy("", request)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(path: str, request: Request):
    who = _who(request)
    if not who:
        if request.url.path.startswith("/api/") or request.method != "GET":
            return JSONResponse({"detail": "log in first"}, 401)
        return RedirectResponse("/login", 303)
    inst = _inst(request)
    desk = _desk(who, inst)
    if not desk:
        return JSONResponse({"detail": "your desk isn't running"}, 503)
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    headers.update({"x-desk-token": desk.token, "x-desk-user": who["name"] or "",
                    "x-forwarded-proto": request.headers.get("x-forwarded-proto", request.url.scheme)})
    url = f"http://127.0.0.1:{desk.port}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    for attempt in range(20):
        try:
            r = await client.request(request.method, url, headers=headers, content=await request.body())
            break
        except httpx.ConnectError:
            if attempt == 19 or request.method != "GET":
                return HTMLResponse(server_mode.PAGE.format(title="Starting", body="<h1>Your desk is starting…</h1>"
                                    "<p>Give it a few seconds, then reload.</p><a class='btn' href='/'>Reload</a>"), 503)
            await asyncio.sleep(0.5)
    out = {k: v for k, v in r.headers.items() if k.lower() not in HOP and k.lower() != "set-cookie"}
    loc = out.get("location")
    if inst != INSTS[0] and loc and loc.startswith("/") and "i=" not in loc:  # keep redirects on this instrument
        out["location"] = loc + ("&" if "?" in loc else "?") + f"i={inst}"
    return Response(r.content, r.status_code, out)
