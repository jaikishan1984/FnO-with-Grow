"""Where a desk keeps its files (user, 2026-12-10: one desk per user, each with its own Groww login).

The owner's desk uses data/ and .secrets/ as before. Each other user's desk is started by the gateway
(app/gateway.py) with DESK_DATA=data/users/<name> and DESK_SECRETS=.secrets/users/<name>.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DESK_DATA") or ROOT / "data")
SECRETS = Path(os.environ.get("DESK_SECRETS") or ROOT / ".secrets")
DATA.mkdir(parents=True, exist_ok=True)
