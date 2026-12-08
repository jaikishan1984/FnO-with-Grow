"""OAuth 2.1 (PKCE + dynamic client registration) against Groww's official MCP server.

Flow (all initiated by the user clicking "Authorize with Groww" on localhost):
  1. Discover metadata  : https://mcp.groww.in/.well-known/oauth-protected-resource
  2. Register a client  : POST {registration_endpoint}   (once; stored in .secrets/)
  3. Redirect user to   : {authorization_endpoint}?...&code_challenge=...   (user logs in on groww.in)
  4. Callback           : /auth/callback?code=...  -> exchange at {token_endpoint}
Tokens are stored only on this machine in .secrets/groww_token.json.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

MCP_URL = "https://mcp.groww.in/mcp/"
# Groww's registration returns a shared client that only allows fixed redirect URIs; this local one is on its
# list. The desk runs a tiny listener on this port that forwards the login back to the main app.
GROWW_CALLBACK = "http://localhost:52155/oauth/callback"
RESOURCE_META = "https://mcp.groww.in/.well-known/oauth-protected-resource"
SECRETS = Path(__file__).resolve().parent.parent / ".secrets"
CLIENT_FILE = SECRETS / "groww_client.json"
TOKEN_FILE = SECRETS / "groww_token.json"
PENDING_FILE = SECRETS / "groww_pending.json"   # in-flight login (state -> PKCE verifier), survives restarts


def _save(path: Path, data: dict) -> None:
    SECRETS.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
    path.chmod(0o600)


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


class GrowwOAuth:
    def __init__(self, redirect_uri: str):
        self.redirect_uri = redirect_uri
        self._pending: dict[str, str] = {}  # state -> code_verifier
        self._meta: dict | None = None

    async def metadata(self) -> dict:
        if self._meta:
            return self._meta
        async with httpx.AsyncClient(timeout=15) as c:
            prm = (await c.get(RESOURCE_META)).json()
            issuer = prm["authorization_servers"][0].rstrip("/")
            asm = (await c.get(f"{issuer}/.well-known/oauth-authorization-server")).json()
        self._meta = {"resource": prm["resource"], **asm}
        return self._meta

    async def _client(self) -> dict:
        client = _load(CLIENT_FILE)
        if client and not (client.get("client_id") or "").strip():
            client = None  # a blank client_id makes Groww's login page hang: register again
        if client and self.redirect_uri in client.get("redirect_uris", []):
            return client
        if client:
            # Groww hands out a shared pre-registered client whose allow-listed redirect URIs ignore ours.
            # Reuse it; GROWW_CALLBACK below is one of its allowed URIs.
            return client
        meta = await self.metadata()
        body = {
            "client_name": "Nifty Options Desk (localhost)",
            "redirect_uris": [self.redirect_uri],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_basic",
        }
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(meta["registration_endpoint"], json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"Client registration failed ({r.status_code}): {r.text[:300]}")
        client = r.json()
        if not (client.get("client_id") or "").strip():
            raise RuntimeError("Groww registration returned no client_id. Click Connect Groww again in a minute.")
        client.setdefault("redirect_uris", [self.redirect_uri])
        _save(CLIENT_FILE, client)
        return client

    async def authorize_url(self) -> str:
        meta = await self.metadata()
        client = await self._client()
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        pend = _load(PENDING_FILE) or {}
        pend = {k: v for k, v in pend.items() if time.time() - v["t"] < 1800}
        pend[state] = {"v": verifier, "t": time.time()}
        _save(PENDING_FILE, pend)
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": self.redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "resource": meta["resource"],
        }
        return f"{meta['authorization_endpoint']}?{urlencode(q)}"

    async def handle_callback(self, code: str, state: str) -> None:
        pend = _load(PENDING_FILE) or {}
        entry = pend.pop(state, None)
        _save(PENDING_FILE, pend)
        verifier = entry and entry["v"]
        if not verifier:
            raise RuntimeError("Unknown or expired login state. Click Authorize again.")
        meta = await self.metadata()
        client = await self._client()
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": verifier,
            "resource": meta["resource"],
        }
        auth = (client["client_id"], client.get("client_secret", ""))
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(meta["token_endpoint"], data=data, auth=auth)
        if r.status_code >= 400:
            raise RuntimeError(f"Token exchange failed ({r.status_code}): {r.text[:300]}")
        tok = r.json()
        tok["obtained_at"] = int(time.time())
        _save(TOKEN_FILE, tok)

    def access_token(self) -> str | None:
        tok = _load(TOKEN_FILE)
        if not tok:
            return None
        exp = tok.get("expires_in")
        if exp and time.time() > tok.get("obtained_at", 0) + int(exp) - 30:
            return None
        return tok.get("access_token")

    def status(self) -> dict:
        tok = _load(TOKEN_FILE)
        if not tok:
            return {"authorized": False}
        exp = tok.get("expires_in")
        expires_at = tok.get("obtained_at", 0) + int(exp) if exp else None
        return {"authorized": self.access_token() is not None, "expires_at": expires_at}

    def logout(self) -> None:
        TOKEN_FILE.unlink(missing_ok=True)
