"""Desk users (user, 2026-12-10): username + password login for everyone, on the Mac and on the server.

- Users live in .secrets/users.json (never in GitHub): salted PBKDF2-SHA256 hashes only, never the passwords.
- Every user gets their OWN desk (user, 2026-12-10): own Groww login, own paper trades, journal, P&L, history; the
  same rules for everyone. app/gateway.py does the login and sends each user to their desk. At most MAX_USERS.
- Roles: "admin" (the owner; also adds/removes users) and "user". The first admin's desk is the original one
  (data/, .secrets/); other users' desks live in data/users/<name>/ and .secrets/users/<name>/.
- Create / change users from the Terminal (the password is typed by you, hidden, and never shown to anyone):
      .venv/bin/python -m app.users add --admin        (asks for the username and password)
      .venv/bin/python -m app.users add <name>            (a user with their own desk)
      .venv/bin/python -m app.users passwd <name>
      .venv/bin/python -m app.users del <name>
      .venv/bin/python -m app.users list
  or as admin on the desk's Users page (/admin/users).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sys
from pathlib import Path

SECRETS = Path(__file__).resolve().parent.parent / ".secrets"
FILE = SECRETS / "users.json"
LOCAL_TOKEN = SECRETS / "local_token"   # lets the desk's own local tools (local_mcp) read the API without a login
ITER = 200_000
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PW = 8
MAX_USERS = 3          # user, 2026-12-10
PORT_BASE = int(__import__("os").environ.get("DESK_PORT_BASE", "8101"))   # desks listen on 127.0.0.1:8101…


def _load() -> dict:
    try:
        return json.loads(FILE.read_text()).get("users", {})
    except (OSError, ValueError):
        return {}


def _save(u: dict) -> None:
    SECRETS.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"users": u}, indent=1))
    tmp.chmod(0o600)
    tmp.replace(FILE)


def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ITER).hex()


def any_users() -> bool:
    return bool(_load())


def get(name: str) -> dict | None:
    return _load().get(name)


def role(u: dict | None) -> str:
    return "admin" if u and u.get("role") == "admin" else "user"


def listing() -> list[dict]:
    return [{"name": k, "role": role(v), "root": v.get("home") == "root"} for k, v in sorted(_load().items())]


def layout() -> dict:
    """Give every user a desk: a local port and (the first admin) the original data folders. Returns all users."""
    u = _load()
    changed = False
    if u and not any(v.get("home") == "root" for v in u.values()):
        first = next((k for k, v in sorted(u.items()) if v.get("role") == "admin"), None) or sorted(u)[0]
        u[first]["home"] = "root"
        changed = True
    used = {v.get("port") for v in u.values()}
    for k in sorted(u):
        if not u[k].get("port"):
            u[k]["port"] = next(p for p in range(PORT_BASE, PORT_BASE + 99) if p not in used)
            used.add(u[k]["port"])
            changed = True
    if changed:
        _save(u)
    return u


def desk_dirs(name: str, u: dict) -> tuple[Path | None, Path | None]:
    """(data, secrets) folders for a user's desk; None = the original data/ and .secrets/."""
    if u.get("home") == "root":
        return None, None
    root = SECRETS.parent
    return root / "data" / "users" / name, SECRETS / "users" / name


def verify(name: str, pw: str) -> bool:
    u = get(name)
    if not u:
        _hash(pw, "00" * 16)  # same time whether or not the user exists
        return False
    return hmac.compare_digest(_hash(pw, u["salt"]), u["hash"])


def fingerprint(name: str) -> str:
    """Changes whenever the password changes: old sessions of that user stop working."""
    u = get(name)
    return u["hash"][:16] if u else ""


def check_new(name: str, pw: str) -> str | None:
    if not NAME_RE.match(name or ""):
        return "Username: 3–32 letters, digits, dot, dash or underscore."
    if len(pw or "") < MIN_PW:
        return f"Password: at least {MIN_PW} characters."
    return None


def set_user(name: str, pw: str, role: str | None = None) -> str | None:
    u = _load()
    if name not in u and len(u) >= MAX_USERS:
        return f"The desk is limited to {MAX_USERS} users."
    salt = secrets.token_hex(16)
    old = u.get(name, {})
    u[name] = {**old, "salt": salt, "hash": _hash(pw, salt), "role": role or old.get("role", "user")}
    _save(u)
    return None


def delete(name: str) -> str | None:
    u = _load()
    if name not in u:
        return "No such user."
    if u[name].get("role") == "admin" and sum(v.get("role") == "admin" for v in u.values()) == 1:
        return "Can't delete the only admin."
    del u[name]
    _save(u)
    return None


def local_token() -> str:
    if not LOCAL_TOKEN.exists():
        SECRETS.mkdir(exist_ok=True)
        LOCAL_TOKEN.write_text(secrets.token_hex(32))
        LOCAL_TOKEN.chmod(0o600)
    return LOCAL_TOKEN.read_text().strip()


def _cli(argv: list[str]) -> int:
    from getpass import getpass
    if not argv or argv[0] not in ("add", "passwd", "del", "list"):
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "list":
        for x in listing():
            print(f"{x['name']}  ({x['role']})")
        return 0
    name = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else input("Username: ").strip()
    if cmd == "del":
        err = delete(name)
        print(err or f"Deleted {name}.")
        return 1 if err else 0
    if cmd == "passwd" and not get(name):
        print("No such user.")
        return 1
    if cmd == "add" and get(name):
        print("That user exists: use passwd to change the password.")
        return 1
    if cmd == "add" and len(_load()) >= MAX_USERS:
        print(f"The desk is limited to {MAX_USERS} users.")
        return 1
    while True:
        p1 = getpass(f"Password for {name} (hidden, at least {MIN_PW} characters): ")
        p2 = getpass("Same again: ")
        err = check_new(name, p1) if p1 == p2 else "They didn't match."
        if not err:
            break
        print(err)
    role = ("admin" if "--admin" in argv else "user") if cmd == "add" else None
    err = set_user(name, p1, role)
    if err:
        print(err)
        return 1
    print(f"{'Added' if cmd == 'add' else 'Changed password for'} {name}" + (f" ({role})" if role else "") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
