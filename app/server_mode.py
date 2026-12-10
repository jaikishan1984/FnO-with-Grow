"""Login + hosted mode.

Login (user, 2026-12-10): as soon as a user exists in .secrets/users.json (app/users.py), every page and API needs a
username + password, on the Mac too: a signed session cookie per user (HttpOnly, SameSite=Lax, Secure on HTTPS),
30 days, ended by a password change. Admin = the owner; viewers (friends) can look but not change anything.
Older servers without users keep working with DESK_PASSWORD (log in as "admin").

Hosted mode (user, 2026-12-09: free cloud server, use from phone): env DESK_HOSTED=1 (or DESK_PASSWORD) on the server:
- Groww login is "paste-back": Groww only allows its fixed localhost return address, so after logging in on groww.in
  the browser lands on a localhost page that doesn't load; the user copies that address and pastes it into the desk,
  which finishes the login (the PKCE verifier never leaves the server).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets
import time
from html import escape
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from . import users

PASSWORD = os.environ.get("DESK_PASSWORD", "")
ON = bool(PASSWORD or os.environ.get("DESK_HOSTED"))   # hosted server (gzip, paste-back Groww login)
# only the admin may change the desk: Groww login/logout, stop trading, approve/reject, practice runs, users
ADMIN_ONLY = ("/auth/", "/api/kill", "/api/signals/", "/api/dryrun/", "/api/groww/call", "/admin")
KEY_FILE = Path(__file__).resolve().parent.parent / ".secrets" / "session_key"
COOKIE = "desk_session"
DAYS = 30
OPEN_PATHS = ("/login", "/healthz")
_fails: list[float] = []


def _key() -> bytes:
    if not KEY_FILE.exists():
        KEY_FILE.parent.mkdir(exist_ok=True)
        KEY_FILE.write_text(secrets.token_hex(32))
        KEY_FILE.chmod(0o600)
    return hashlib.sha256(KEY_FILE.read_text().strip().encode() + PASSWORD.encode()).digest()


def auth_on() -> bool:
    return users.any_users() or bool(PASSWORD)


def _fp(name: str) -> str:
    if users.any_users():
        return users.fingerprint(name)
    return hashlib.sha256(PASSWORD.encode()).hexdigest()[:16] if name == "admin" and PASSWORD else ""


def _sign(name: str, exp: int) -> str:
    sig = hmac.new(_key(), f"{name}|{exp}|{_fp(name)}".encode(), hashlib.sha256).hexdigest()
    return f"{name}:{exp}:{sig}"


def session_user(tok: str | None) -> dict | None:
    """{"name", "role"} for a valid cookie, else None."""
    try:
        name, exp, _ = (tok or "").split(":", 2)
        if int(exp) <= time.time() or not _fp(name) or not hmac.compare_digest(tok, _sign(name, int(exp))):
            return None
    except ValueError:
        return None
    u = users.get(name)
    return {"name": name, "role": u.get("role", "viewer") if u else "admin"}


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#f5f5f7;
font:16px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",sans-serif}}
.box{{width:min(440px,92vw);background:#1c1c1e;border-radius:22px;padding:26px 24px}}
h1{{margin:0 0 6px;font-size:24px;letter-spacing:-.02em}} p{{color:#98989f;margin:6px 0 14px;font-size:14px}}
input,textarea{{width:100%;box-sizing:border-box;background:#2c2c2e;border:0;border-radius:12px;color:#f5f5f7;font:inherit;padding:12px 14px;margin:6px 0}}
textarea{{height:96px;font-size:13px}}
button,a.btn{{display:block;width:100%;box-sizing:border-box;text-align:center;margin-top:10px;background:#0a84ff;color:#fff;border:0;border-radius:12px;
padding:12px;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}}
a.btn.alt{{background:#2c2c2e}} .err{{color:#ff453a;font-size:14px}} ol{{padding-left:20px;color:#d1d1d6;font-size:14px}} li{{margin:6px 0}}
</style></head><body><div class="box">{body}</div></body></html>"""


def login_page(error: str = "") -> HTMLResponse:
    body = (f"<h1>Nifty Options Desk</h1><p>Log in with your username and password.</p>"
            + (f'<div class="err">{escape(error)}</div>' if error else "")
            + '<form method="post" action="/login">'
            '<input name="username" placeholder="Username" autofocus autocomplete="username" autocapitalize="none">'
            '<input type="password" name="password" placeholder="Password" autocomplete="current-password">'
            '<button>Log in</button></form>')
    return HTMLResponse(PAGE.format(title="Desk login", body=body), 401 if error else 200)


async def form(request: Request) -> dict:
    """Simple URL-encoded form reader (no python-multipart dependency)."""
    from urllib.parse import parse_qs
    q = parse_qs((await request.body()).decode("utf-8", "replace"))
    return {k: v[0] for k, v in q.items()}


async def login_post(request: Request):
    form_ = await form(request)
    now = time.time()
    _fails[:] = [x for x in _fails if now - x < 900]
    if len(_fails) >= 10:  # 10 wrong tries in 15 min: wait
        return login_page("Too many wrong tries. Wait 15 minutes.")
    name, pw = str(form_.get("username", "")).strip(), str(form_.get("password", ""))
    if users.any_users():
        ok = users.verify(name, pw)
    else:  # older server: the single desk password, user "admin"
        ok = bool(PASSWORD) and name == "admin" and hmac.compare_digest(pw.encode(), PASSWORD.encode())
    if not ok:
        _fails.append(now)
        await asyncio.sleep(1)
        return login_page("Wrong username or password.")
    resp = RedirectResponse("/", 303)
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(COOKIE, _sign(name, int(now) + DAYS * 86400), max_age=DAYS * 86400, httponly=True, samesite="lax", secure=https)
    return resp


def logout():
    resp = RedirectResponse("/login", 303)
    resp.delete_cookie(COOKIE)
    return resp


async def guard(request: Request, call_next):
    """Middleware: once users exist, everything except the login page needs a valid session; admin-only paths need
    the admin. The desk's own local tools (local_mcp, on this machine) send X-Desk-Token and read as a viewer."""
    path = request.url.path
    gw = os.environ.get("DESK_GATEWAY_TOKEN")
    if gw:  # a user's desk behind app/gateway.py: only the gateway (which did the login) may talk to it
        if path == "/healthz" or hmac.compare_digest(request.headers.get("x-desk-token", ""), gw):
            request.state.user = {"name": request.headers.get("x-desk-user", "local"), "role": "admin"}
            return await call_next(request)
        return JSONResponse({"detail": "use the desk's main address"}, 403)
    if not auth_on() or path in OPEN_PATHS:
        request.state.user = {"name": "local", "role": "admin"}
        return await call_next(request)
    who = session_user(request.cookies.get(COOKIE))
    if not who and hmac.compare_digest(request.headers.get("x-desk-token", ""), users.local_token()):
        who = {"name": "local-tools", "role": "viewer"}
    if not who:
        if path.startswith("/api/") or request.method != "GET":
            return JSONResponse({"detail": "log in first"}, 401)
        return RedirectResponse("/login", 303)
    if who["role"] != "admin" and path.startswith(ADMIN_ONLY):
        return JSONResponse({"detail": "only the desk admin can do this"}, 403)
    request.state.user = who
    return await call_next(request)


def groww_paste_page(authorize_url: str, error: str = "") -> HTMLResponse:
    body = ("<h1>Connect Groww</h1><p>Groww only sends logins back to a <b>localhost</b> address, so this takes one copy-paste.</p>"
            "<ol><li>Tap <b>Open Groww login</b> and log in on groww.in.</li>"
            "<li>You land on a page that <b>doesn't load</b> (localhost…). That's expected.</li>"
            "<li>Copy the <b>whole address</b> from the address bar and paste it below.</li></ol>"
            f'<a class="btn" href="{escape(authorize_url)}" target="_blank" rel="noopener">Open Groww login</a>'
            + (f'<div class="err">{escape(error)}</div>' if error else "")
            + '<form method="post" action="/auth/paste"><textarea name="url" placeholder="http://localhost:52155/oauth/callback?code=…&amp;state=…"></textarea>'
            '<button>Finish login</button></form><a class="btn alt" href="/">Back to the desk</a>')
    return HTMLResponse(PAGE.format(title="Connect Groww", body=body), 400 if error else 200)


def parse_pasted(url: str) -> dict:
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(url.strip()).query)
    return {k: v[0] for k, v in q.items()}
