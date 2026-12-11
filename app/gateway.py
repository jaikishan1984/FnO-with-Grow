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
    yield
    cb.cancel()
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


BULL_SVG = """<svg viewBox="0 0 200 160" class="beast bull" aria-label="bull"><g fill="none" stroke-linecap="round" stroke-linejoin="round">
<path d="M52 58 C30 52 18 34 22 14 C30 30 42 38 62 42" stroke="#30d158" stroke-width="7"/>
<path d="M148 58 C170 52 182 34 178 14 C170 30 158 38 138 42" stroke="#30d158" stroke-width="7"/></g>
<path d="M58 44 Q100 26 142 44 Q160 70 146 104 Q136 132 100 140 Q64 132 54 104 Q40 70 58 44Z" fill="#163d22" stroke="#30d158" stroke-width="4"/>
<path d="M54 56 Q36 60 30 72 Q46 76 58 70Z M146 56 Q164 60 170 72 Q154 76 142 70Z" fill="#30d158"/>
<circle cx="80" cy="76" r="6" fill="#30d158"/><circle cx="120" cy="76" r="6" fill="#30d158"/>
<ellipse cx="100" cy="116" rx="26" ry="16" fill="#1f5a30" stroke="#30d158" stroke-width="3"/>
<circle cx="90" cy="116" r="4" fill="#30d158"/><circle cx="110" cy="116" r="4" fill="#30d158"/>
<path d="M100 132 q-6 10 0 16 q6 -6 0 -16" fill="none" stroke="#30d158" stroke-width="3"/></svg>"""

BEAR_SVG = """<svg viewBox="0 0 200 160" class="beast bear" aria-label="bear">
<circle cx="56" cy="40" r="20" fill="#4a1714" stroke="#ff453a" stroke-width="4"/><circle cx="56" cy="40" r="9" fill="#ff453a"/>
<circle cx="144" cy="40" r="20" fill="#4a1714" stroke="#ff453a" stroke-width="4"/><circle cx="144" cy="40" r="9" fill="#ff453a"/>
<path d="M100 34 C146 34 166 64 162 96 C158 128 132 146 100 146 C68 146 42 128 38 96 C34 64 54 34 100 34Z" fill="#3a1210" stroke="#ff453a" stroke-width="4"/>
<path d="M70 76 l16 6 M130 76 l-16 6" stroke="#ff453a" stroke-width="5" stroke-linecap="round"/>
<circle cx="80" cy="88" r="5" fill="#ff453a"/><circle cx="120" cy="88" r="5" fill="#ff453a"/>
<ellipse cx="100" cy="118" rx="24" ry="17" fill="#5c1b17" stroke="#ff453a" stroke-width="3"/>
<path d="M90 110 Q100 104 110 110 Q100 120 90 110Z" fill="#ff453a"/>
<path d="M92 128 Q100 122 108 128" fill="none" stroke="#ff453a" stroke-width="3" stroke-linecap="round"/></svg>"""


def _candles_svg() -> str:
    """A small decorative candle chart (green up-trend, red pullbacks) behind the greeting."""
    import random
    rnd = random.Random(7)
    x, y, out = 10, 120.0, []
    for i in range(34):
        up = rnd.random() < 0.62
        body = rnd.uniform(6, 16)
        o, c = (y, y - body) if up else (y, y + body * 0.7)
        hi, lo = min(o, c) - rnd.uniform(2, 7), max(o, c) + rnd.uniform(2, 7)
        col = "#30d158" if up else "#ff453a"
        out.append(f'<line x1="{x + 4}" y1="{hi:.0f}" x2="{x + 4}" y2="{lo:.0f}" stroke="{col}" stroke-width="1.5"/>'
                   f'<rect x="{x}" y="{min(o, c):.0f}" width="8" height="{abs(c - o):.0f}" rx="1.5" fill="{col}"/>')
        y = max(25, min(140, c))
        x += 15
    return f'<svg class="candles" viewBox="0 0 520 160" preserveAspectRatio="none">{"".join(out)}</svg>'


HOME_MEDIA = ROOT / "static" / "home"


def _media(stem: str, exts: tuple[str, ...]) -> str | None:
    """The user's own file in static/home (bull.png, bear.jpg, theme.mp3 …), else None."""
    for ext in exts:
        if (HOME_MEDIA / f"{stem}.{ext}").is_file():
            return f"{stem}.{ext}"
    return None


def _photo(stem: str, svg: str) -> str:
    f = _media(stem, ("png", "jpg", "jpeg", "webp"))
    return f'<img class="beast photo {stem}" src="/home-media/{f}" alt="{stem}">' if f else svg


# user, 2026-12-11: soft background music on the home page, with a 🔊/🔇 button (remembered in the browser). Browsers only
# allow sound after the first click/tap/key on a page, so it starts then if autoplay is blocked.
MUSIC_JS = """<script>(function(){
const btn=document.getElementById('music'); const file=btn.dataset.src; let on=localStorage.getItem('deskMusic')!=='off';
let el=null, ctx=null, timer=null;
function synth(){ // a short ORIGINAL calm motif (used only when no theme.mp3 is present)
  ctx=ctx||new (window.AudioContext||window.webkitAudioContext)(); if(ctx.state==='suspended') ctx.resume();
  const notes=[220,261.6,329.6,392,329.6,261.6,246.9,293.7,349.2,293.7], step=0.62; let i=0;
  const play=()=>{const t=ctx.currentTime, o=ctx.createOscillator(), g=ctx.createGain(), f=notes[i++%notes.length];
    o.type='sine'; o.frequency.value=f; g.gain.setValueAtTime(0,t); g.gain.linearRampToValueAtTime(0.05,t+0.08);
    g.gain.exponentialRampToValueAtTime(0.0008,t+1.5); o.connect(g).connect(ctx.destination); o.start(t); o.stop(t+1.6);};
  play(); timer=setInterval(play, step*1000);
}
function start(){ if(!on) return;
  if(file){ el=el||Object.assign(new Audio(file),{loop:true,volume:0.25}); return el.play(); }
  if(!timer) synth(); return Promise.resolve(); }
function stop(){ if(el) el.pause(); if(timer){clearInterval(timer); timer=null;} }
function draw(){ btn.textContent=on?'🔊 Music on':'🔇 Music off'; btn.classList.toggle('off',!on); }
btn.onclick=(e)=>{e.stopPropagation(); on=!on; localStorage.setItem('deskMusic',on?'on':'off'); draw(); on?start():stop();};
draw();
const kick=()=>{ start(); document.removeEventListener('pointerdown',kick); document.removeEventListener('keydown',kick); };
const p=file&&on?start():null;
if(p&&p.catch) p.catch(()=>{document.addEventListener('pointerdown',kick); document.addEventListener('keydown',kick);});
else if(on&&!file){document.addEventListener('pointerdown',kick); document.addEventListener('keydown',kick);}
})();</script>"""


CREDITS = [  # free-licensed media in static/home (user, 2026-12-11); CC licences need this attribution
    ("Bull & Bear sculpture, Frankfurt Stock Exchange", "Dietmar Rabich", "CC BY-SA 4.0",
     "https://commons.wikimedia.org/wiki/File:Frankfurt_am_Main,_Skulptur_-Bulle_%26_B%C3%A4r-_--_2015_--_6763.jpg"),
    ("Statue of Bull in front of BSE Mumbai", "Pradeep717", "CC BY-SA 4.0",
     "https://commons.wikimedia.org/wiki/File:Statue_of_Bull_in_front_of_BSE_Mumbai.jpg"),
    ("Standing Alaskan Coastal Brown bear", "Alan Vernon", "CC BY 2.0",
     "https://commons.wikimedia.org/wiki/File:Standing_Alaskan_Coastal_Brown_bear.jpg"),
    ("Music: “Hitman”", "Kevin MacLeod (incompetech.com)", "CC BY 4.0",
     "https://commons.wikimedia.org/wiki/File:Hitman_by_Kevin_MacLeod.ogg"),
]


def _hero(hello: str, name: str, n) -> str:
    """Apple-style hero: the Frankfurt Bull & Bear photo full width, the greeting on it; then a bull tile and a bear tile."""
    hero = _media("hero", ("jpg", "jpeg", "webp", "png"))
    bg = f"background-image:linear-gradient(180deg,rgba(0,0,0,.05) 20%,rgba(0,0,0,.55) 60%,#000 100%),url('/home-media/{hero}')" if hero else ""
    who = f', <span class="nm">{escape(name)}</span>' if name else ""
    def tile(stem: str, svg: str, kind: str, title: str, line: str) -> str:
        f = _media(stem, ("jpg", "jpeg", "webp", "png"))
        pic = f'<div class="pic" style="background-image:url(\'/home-media/{f}\')"></div>' if f else f'<div class="pic svg">{svg}</div>'
        return f'<div class="tile {kind}">{pic}<div class="cap"><div class="k">{title}</div><p>{line}</p></div></div>'
    return f"""<section class="hero{' photo' if hero else ''}" style="{bg}">{'' if hero else _candles_svg()}
  <div class="htext"><div class="date">{n:%A, %-d %B %Y · %H:%M} IST</div>
  <h1>{hello}{who}.</h1>
  <p>How are you today? We wish you a calm, focused session and the best of luck. Bulls or bears, the market rewards
  <b>discipline</b>: trade only your rules, keep every stop, and walk away when the day is done.</p></div>
</section>
<div class="tags"><span>✅ Only your tested setups</span><span>🛑 A stop on every trade</span><span>1️⃣ One trade at a time</span>
<span>⏰ Respect the last-entry time</span><span>🧘 No revenge trades</span></div>
<section class="duo">
  {tile("bull", BULL_SVG, "bull", "🐂 The Bull", "Markets rise in steps. Ride the trend only when your setup says so, with a stop below.")}
  {tile("bear", BEAR_SVG, "bear", "🐻 The Bear", "Markets fall fast. Protect capital first: keep the stop, size small, never average a loser.")}
</section>"""


def _home_page(items: list[dict], chosen: list[str] | None, who: dict | None = None, err: str = "") -> HTMLResponse:
    """User, 2026-12-11: localhost:8000 opens HERE: a greeting, bull & bear, the risk in SEBI's numbers, and the desks to
    choose for today (checkboxes). Only the chosen desks show as tabs afterwards."""
    from datetime import datetime
    from .indicators import IST
    n = datetime.now(IST)
    hello = "Good morning" if n.hour < 12 else "Good afternoon" if n.hour < 17 else "Good evening"
    name = (who or {}).get("name") or ""
    name = "" if name in ("local", "None") else name
    cards = []
    for x in items:
        ses = x.get("session") or {}
        is_open = bool(ses.get("open"))
        tick = (x["key"] in chosen) if chosen else is_open   # first visit of the day: the markets open now are ticked
        state = (("stopped", "■ Trading stopped") if x.get("kill") else ("live", "🔴 LIVE trading") if x.get("live_on")
                 else ("paper", "📝 Paper trading")) if not x.get("down") else ("paper", "Desk starting…")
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
          <div class="mk {'open' if is_open else 'off'}">{'🟢 Open now' if is_open else '⚫ Off hours'}</div>
          <div class="hr">{escape(ses.get('exchange') or '')} · {escape(ses.get('hours') or '')}</div>
          {'' if is_open else f'<div class="hr">{escape((ses.get("status") or "").replace("Off hours · not available to trade now · ", ""))}</div>'}
          <div class="ds {state[0]}">{escape(state[1])}</div>{warn}</label>""")
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Options Desk · Choose your desks</title><style>
*{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(1200px 600px at 15% -10%,#0f2a18 0,transparent 60%),
radial-gradient(1000px 600px at 95% 0,#2a0f0f 0,transparent 55%),#000;color:#f5f5f7;
font:16px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI","Helvetica Neue",sans-serif;min-height:100vh}}
.wrap{{max-width:1040px;margin:0 auto;padding:28px 18px 40px}}
.hero{{position:relative;min-height:440px;border-radius:30px;overflow:hidden;display:flex;align-items:flex-end;
background:#0b0b0c center/cover no-repeat;border:1px solid #1c1c1e}}
.hero:not(.photo){{background:linear-gradient(180deg,#151517,#0b0b0c)}}
.candles{{position:absolute;inset:auto 0 0 0;width:100%;height:60%;opacity:.14;pointer-events:none}}
.htext{{position:relative;padding:34px 34px 30px;max-width:720px}}
.hero .date{{color:rgba(255,255,255,.75);font-size:14px;font-weight:600;letter-spacing:.02em;text-transform:uppercase}}
.hero h1{{margin:6px 0 10px;font-size:clamp(34px,5.4vw,58px);line-height:1.04;letter-spacing:-.035em;font-weight:700}}
.hero h1 .nm{{background:linear-gradient(90deg,#ffd60a,#30d158);-webkit-background-clip:text;background-clip:text;color:transparent}}
.hero p{{margin:0;color:rgba(255,255,255,.86);font-size:17px;line-height:1.5}}
.tags{{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin:18px 0 6px}}
.tags span{{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:999px;padding:6px 13px;font-size:13px;color:#d1d1d6}}
.duo{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:18px}}
.tile{{position:relative;border-radius:26px;overflow:hidden;min-height:300px;background:#1c1c1e;display:flex;align-items:flex-end}}
.tile .pic{{position:absolute;inset:0;background:center/cover no-repeat;transition:transform .6s ease}}
.tile:hover .pic{{transform:scale(1.04)}}
.tile .pic.svg{{display:grid;place-items:center}} .tile .pic.svg svg{{width:60%;height:auto}}
.tile::after{{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(0,0,0,0) 35%,rgba(0,0,0,.85) 100%)}}
.tile .cap{{position:relative;z-index:1;padding:20px 22px}} .tile .k{{font-size:24px;font-weight:700;letter-spacing:-.02em}}
.tile.bull .k{{color:#30d158}} .tile.bear .k{{color:#ff6961}} .tile p{{margin:4px 0 0;color:rgba(255,255,255,.85);font-size:14px}}
.beast{{width:150px;height:120px}}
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
.photo{{object-fit:cover;border-radius:22px;border:2px solid #30d158;height:130px}} .photo.bear{{border-color:#ff453a}}
.music{{position:fixed;right:16px;bottom:16px;z-index:9;border:0;border-radius:999px;padding:9px 14px;font:600 13px/1 inherit;
background:#1c1c1e;color:#f5f5f7;box-shadow:0 4px 18px rgba(0,0,0,.5);cursor:pointer;border:1px solid #3a3a3c}}
.music.off{{color:#8e8e93}}
@media(max-width:720px){{.hero{{min-height:380px}}.htext{{padding:24px 20px}}.duo{{grid-template-columns:1fr}}.tile{{min-height:240px}}
.risk{{grid-template-columns:1fr}}}}
.credits{{font-size:11px;color:#636366;text-align:center;margin-top:8px;line-height:1.6}} .credits a{{color:#8e8e93}}
</style></head><body><div class="wrap">
<button id="music" class="music" data-src="{'/home-media/' + _media('theme', ('ogg', 'm4a', 'mp3')) if _media('theme', ('ogg', 'm4a', 'mp3')) else ''}">🔊 Music on</button>
{_hero(hello, name, n)}
<h2>Which desks do you want to trade today?</h2>
<p class="sub">Tick one or more. Only these show on screen; change it any time with the 🏠 Choose desks button.</p>
{f'<div class="err">{escape(err)}</div>' if err else ''}
<form method="post" action="/home"><div class="grid">{''.join(cards)}</div>
<button class="go">Open selected desks →</button></form>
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
<div class="credits">{" · ".join(f'{escape(t)} by {escape(a)}, <a href="{u}" target="_blank" rel="noopener">{escape(l)}</a>' for t, a, l, u in CREDITS if _media("hero" if "Frankfurt" in t else "bull" if "Bull in" in t else "bear" if "bear" in t else "theme", ("jpg", "ogg", "mp3", "png", "webp")))}</div>
</div>{MUSIC_JS}</body></html>"""
    return HTMLResponse(page, 400 if err else 200)


@app.get("/home-media/{name}")
def home_media(name: str, request: Request):
    """The user's own home-page files (static/home): only bull/bear pictures and the theme audio."""
    if not _who(request):
        return JSONResponse({"detail": "log in first"}, 401)
    stem, _, ext = name.rpartition(".")
    if stem not in ("bull", "bear", "theme", "hero") or ext not in ("png", "jpg", "jpeg", "webp", "mp3", "m4a", "ogg") \
            or not (HOME_MEDIA / name).is_file():
        return JSONResponse({"detail": "not found"}, 404)
    return FileResponse(HOME_MEDIA / name)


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
