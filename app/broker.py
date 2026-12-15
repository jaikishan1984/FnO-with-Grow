"""Which broker this desk connects to (user, 2026-12-14: "we will have a drop down to which broker you wanted to connect").

groww (default, unchanged) or dhan. One choice per desk, saved in <desk data>/broker.json; the same broker gives the desk
its market data AND (when Live is ON) its real orders. Switching is refused while Live is ON or a live trade is open.
"""
from __future__ import annotations

import json
import time

from .paths import DATA

FILE = DATA / "broker.json"
BROKERS = {"groww": "Groww", "dhan": "Dhan"}
DEFAULT = "groww"


def current() -> str:
    try:
        b = json.loads(FILE.read_text()).get("broker")
    except (OSError, ValueError):
        b = None
    return b if b in BROKERS else DEFAULT


def label(b: str | None = None) -> str:
    return BROKERS[b or current()]


def set_broker(b: str) -> None:
    if b not in BROKERS:
        raise ValueError(f"unknown broker {b!r}")
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"broker": b, "since": time.time()}))
    tmp.replace(FILE)


def options() -> list[dict]:
    return [{"key": k, "label": v} for k, v in BROKERS.items()]
