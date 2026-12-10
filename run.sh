#!/usr/bin/env bash
# Start the Nifty Options Desk on http://localhost:8000
cd "$(dirname "$0")"
export PYTHONUTF8=1   # config files contain ₹ etc.: read everything as UTF-8 on every OS
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
# login + one desk per user, each with its own Groww (app/gateway.py)
exec .venv/bin/uvicorn app.gateway:app --host 127.0.0.1 --port 8000 "$@"
