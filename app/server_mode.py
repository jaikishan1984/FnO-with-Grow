"""Hosted mode (user, 2026-12-09: run the desk on a free cloud server, use it from phone or any computer).

Turned on by the environment variable DESK_PASSWORD (set on the server only; on the Mac nothing changes):
- every page and API needs the desk password: a signed session cookie (HttpOnly, SameSite=Lax, Secure on HTTPS);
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

PASSWORD = os.environ.get("DESK_PASSWORD", "")
ON = bool(PASSWORD)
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
    # changing DESK_PASSWORD logs everyone out
    return hashlib.sha256(KEY_FILE.read_text().strip().encode() + PASSWORD.encode()).digest()


def _sign(exp: int) -> str:
    return f"{exp}.{hmac.new(_key(), str(exp).encode(), hashlib.sha256).hexdigest()}"


def _valid(tok: str | None) -> bool:
    try:
        exp, _ = (tok or "").split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(tok, _sign(int(exp)))
    except ValueError:
        return False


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
    body = (f"<h1>Nifty Options Desk</h1><p>Enter the desk password.</p>"
            + (f'<div class="err">{escape(error)}</div>' if error else "")
            + '<form method="post" action="/login"><input type="password" name="password" autofocus autocomplete="current-password">'
            '<button>Open the desk</button></form>')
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
    if not hmac.compare_digest(str(form_.get("password", "")).encode(), PASSWORD.encode()):
        _fails.append(now)
        await asyncio.sleep(1)
        return login_page("Wrong password.")
    resp = RedirectResponse("/", 303)
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(COOKIE, _sign(int(now) + DAYS * 86400), max_age=DAYS * 86400, httponly=True, samesite="lax", secure=https)
    return resp


async def guard(request: Request, call_next):
    """Middleware: everything except the login page needs a valid session."""
    if not ON or request.url.path in OPEN_PATHS or _valid(request.cookies.get(COOKIE)):
        return await call_next(request)
    if request.url.path.startswith("/api/") or request.method != "GET":
        return JSONResponse({"detail": "log in first"}, 401)
    return RedirectResponse("/login", 303)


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
