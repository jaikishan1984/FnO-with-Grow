"""Where a desk keeps its files: data/ and .secrets/ (env DESK_DATA / DESK_SECRETS override; the gateway uses them for
the NATURALGAS/BANKNIFTY/SENSEX desks' data folders). User, 2026-12-11: no users or logins any more, one owner."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DESK_DATA") or ROOT / "data")
SECRETS = Path(os.environ.get("DESK_SECRETS") or ROOT / ".secrets")
DATA.mkdir(parents=True, exist_ok=True)

PORT_BASE = int(os.environ.get("DESK_PORT_BASE", "8101"))   # desks listen on 127.0.0.1:8101, 8111, 8121, 8131
_LOCAL_TOKEN = ROOT / ".secrets" / "local_token"            # the desk's own local tools (local_mcp) send this header


def local_token() -> str:
    import secrets
    if not _LOCAL_TOKEN.exists():
        _LOCAL_TOKEN.parent.mkdir(exist_ok=True)
        _LOCAL_TOKEN.write_text(secrets.token_hex(32))
        _LOCAL_TOKEN.chmod(0o600)
    return _LOCAL_TOKEN.read_text().strip()
