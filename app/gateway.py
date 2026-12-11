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
    """User, 2026-12-11: every instrument at a glance (the tabs on top of each page)."""
    who = _who(request)
    if not who:
        return JSONResponse({"detail": "log in first"}, 401)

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

    return {"instruments": await asyncio.gather(*(one(k) for k in INSTS))}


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
