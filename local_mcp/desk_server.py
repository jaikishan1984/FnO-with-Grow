"""Read-only MCP server (stdio) that lets Claude look at the running Nifty Options Desk.

It deliberately has NO order tools: Claude can read charts, rule readiness, signals,
positions and backtests, and explain them. Orders happen only when you click Approve.
Registered in .mcp.json as "nifty-desk". Requires the desk running on localhost:8000.
"""
import json
import sys
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
# the desk asks for a login once users exist; its own local tools use the local token instead (read-only viewer)
_TOK = Path(__file__).resolve().parent.parent / ".secrets" / "local_token"

TOOLS = [
    {"name": "desk_state", "description": "Current desk state: spot, data source, Groww auth, mode, guardrails, setup readiness (each rule condition pass/fail with values), recent signals and positions.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "candles", "description": "Recent NIFTY candles (IST epoch seconds) with EMA 9/15/20 and supertrend direction.",
     "inputSchema": {"type": "object", "properties": {"tf": {"type": "string", "enum": ["5m", "15m"]}, "limit": {"type": "integer", "default": 60}}, "required": ["tf"]}},
    {"name": "rules", "description": "The active rule set from config/rules.yaml and any validation errors.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "backtest", "description": "Replay the active rules over loaded candles (index-point SL/target; no premium, costs or slippage).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "journal", "description": "Recent journal events (signals, approvals, paper/live orders).",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 50}}}},
    {"name": "groww_tools", "description": "List the tools Groww's official MCP server exposes for the authorized account (names, descriptions, schemas).",
     "inputSchema": {"type": "object", "properties": {}}},
]


def get(path: str):
    try:
        req = urllib.request.Request(BASE + path, headers={"X-Desk-Token": _TOK.read_text().strip()} if _TOK.exists() else {})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"error": e.code, "detail": e.read().decode()[:1000]}
    except OSError as e:
        return {"error": f"Desk not reachable at {BASE} ({e}). Start it with ./run.sh"}


def call(name: str, args: dict):
    if name == "desk_state":
        return get("/api/state")
    if name == "candles":
        d = get(f"/api/candles?tf={args.get('tf', '5m')}&limit={int(args.get('limit', 60))}")
        if "candles" in d:
            d["rows"] = [{**c, "ema9": d["ema9"][i], "ema15": d["ema15"][i], "ema20": d["ema20"][i], "st": d["supertrend_dir"][i]} for i, c in enumerate(d["candles"])]
            for k in ("candles", "ema9", "ema15", "ema20", "ema21", "supertrend_dir"):
                d.pop(k)
        return d
    if name == "rules":
        return get("/api/rules")
    if name == "backtest":
        return get("/api/backtest")
    if name == "journal":
        return get(f"/api/journal?limit={int(args.get('limit', 50))}")
    if name == "groww_tools":
        return get("/api/groww/tools")
    raise ValueError(f"unknown tool {name}")


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue  # notification
        if method == "initialize":
            res = {"protocolVersion": msg["params"].get("protocolVersion", "2025-06-18"),
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "nifty-desk", "version": "0.1"}}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                out = call(msg["params"]["name"], msg["params"].get("arguments") or {})
                res = {"content": [{"type": "text", "text": json.dumps(out, default=str)}]}
            except Exception as e:  # noqa: BLE001
                res = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        elif method == "ping":
            res = {}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": method}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
