"""Minimal MCP client over Streamable HTTP (JSON-RPC 2.0), bearer-token auth.

Written by hand because the official `mcp` SDK doesn't build on Python 3.15 yet.
Supports: initialize, tools/list, tools/call. Handles JSON and SSE responses.
"""
from __future__ import annotations

import itertools
import json
from typing import Any

import httpx

PROTOCOL_VERSION = "2025-06-18"


class MCPError(RuntimeError):
    pass


class MCPClient:
    def __init__(self, url: str, token_provider):
        self.url = url
        self.token_provider = token_provider
        self.session_id: str | None = None
        self.server_info: dict | None = None
        self._ids = itertools.count(1)
        self._tools: list[dict] | None = None

    def _headers(self) -> dict:
        tok = self.token_provider()
        if not tok:
            raise MCPError("Not authorized with Groww. Click 'Authorize with Groww'.")
        h = {
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    async def _post(self, payload: dict) -> dict | None:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(self.url, headers=self._headers(), json=payload)
        if r.status_code == 401:
            raise MCPError("Groww rejected the token (401). Authorize again.")
        if r.status_code == 404 and self.session_id:
            self.session_id = None  # session expired; caller re-initializes
            raise MCPError("MCP session expired")
        if r.status_code >= 400:
            raise MCPError(f"MCP HTTP {r.status_code}: {r.text[:300]}")
        if sid := r.headers.get("mcp-session-id"):
            self.session_id = sid
        if "id" not in payload:
            return None
        ctype = r.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    msg = json.loads(line[5:].strip())
                    if msg.get("id") == payload["id"]:
                        return msg
            raise MCPError("No response in SSE stream")
        return r.json() if r.text else None

    async def _rpc(self, method: str, params: dict | None = None) -> Any:
        msg = await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}})
        if msg is None:
            raise MCPError(f"Empty response to {method}")
        if "error" in msg:
            raise MCPError(f"{method}: {msg['error']}")
        return msg.get("result")

    async def ensure_session(self) -> None:
        if self.session_id and self.server_info:
            return
        res = await self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "nifty-options-desk", "version": "0.1"},
        })
        self.server_info = res.get("serverInfo")
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def list_tools(self, refresh: bool = False) -> list[dict]:
        if self._tools is not None and not refresh:
            return self._tools
        await self.ensure_session()
        tools, cursor = [], None
        while True:
            res = await self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                break
        self._tools = tools
        return tools

    async def call_tool(self, name: str, arguments: dict) -> Any:
        """Returns structuredContent if present, else parsed JSON text, else raw text."""
        try:
            await self.ensure_session()
            res = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        except MCPError as e:
            if "session expired" not in str(e):
                raise
            await self.ensure_session()
            res = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            raise MCPError(f"Tool {name} error: {_text(res)[:500]}")
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        txt = _text(res)
        try:
            return json.loads(txt)
        except (json.JSONDecodeError, TypeError):
            return txt

    def reset(self) -> None:
        self.session_id = None
        self.server_info = None
        self._tools = None


def _text(res: dict) -> str:
    return "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
