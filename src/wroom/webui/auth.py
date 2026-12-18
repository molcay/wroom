"""HTTP Basic auth for the web UI: one account, stored as a salted scrypt hash in .webui-auth.

    wr webui --set-password        # asks for a username and a password (twice)

With no account yet, the server starts in setup mode: a browser on the same computer
(http://localhost:<port>/) is offered a form to create it; every other device is refused until then.

The browser asks for the login once and then sends it with every request (page, API, event
stream, audio). Plain HTTP on the local network: anyone who can watch that traffic can read it.

Checking a password costs a deliberately slow scrypt, so a correct `Authorization` header is
remembered (as its SHA-256) for the life of the server; wrong ones are counted per client
address, and an address with too many recent failures is refused for a while.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import getpass
import hashlib
import json
import os
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

REALM = "Writers' room"
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
MAX_FAILURES = 10        # wrong logins per address …
FAILURE_WINDOW = 300.0   # … within this many seconds, then refused until the oldest one expires
MIN_PASSWORD = 8

UNAUTHORISED_PAGE = ("<!doctype html><meta name=viewport content='width=device-width'>"
                     "<body style='font:16px system-ui;padding:2em'>"
                     "<h2>Writers' room</h2><p>Log in with the web UI account. "
                     "To set or change it, run <code>wr webui --set-password</code> on the Mac.</p>")


SETUP_ELSEWHERE_PAGE = ("<!doctype html><meta name=viewport content='width=device-width'>"
                        "<body style='font:16px system-ui;padding:2em'>"
                        "<h2>Writers' room</h2><p>The web UI has no account yet. Create it from the computer "
                        "running the web UI (open <code>http://localhost:&lt;port&gt;/</code> there), or run "
                        "<code>wr webui --set-password</code> on it.</p>")

SETUP_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Writers' room: create the account</title>
<body style="font:16px system-ui;padding:2em;max-width:30em">
<h2>Writers' room</h2>
<p>Create the web UI's account. Every device (this one too) logs in with it.</p>
<form id="f">
  <p><label>Username<br><input id="u" autocomplete="username" required style="font:inherit;width:100%"></label></p>
  <p><label>Password (at least {{min}} characters)<br><input id="p" type="password" autocomplete="new-password" required minlength="{{min}}" style="font:inherit;width:100%"></label></p>
  <p><label>Again<br><input id="p2" type="password" autocomplete="new-password" required style="font:inherit;width:100%"></label></p>
  <p><button style="font:inherit">Create the account</button> <span id="msg"></span></p>
</form>
<script>
document.getElementById("f").onsubmit = async (e) => {
  e.preventDefault();
  const msg = document.getElementById("msg"), v = (id) => document.getElementById(id).value;
  if (v("p") !== v("p2")) { msg.textContent = "The passwords don't match."; return; }
  const r = await fetch("/api/setup", { method: "POST", headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ user: v("u"), password: v("p") }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { msg.textContent = j.error || r.statusText; return; }
  msg.textContent = "Created. Log in with it now.";
  setTimeout(() => location.reload(), 800);
};
</script>""".replace("{{min}}", str(MIN_PASSWORD))

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class AccountError(Exception):
    pass


def _hash(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)


@dataclass(frozen=True)
class Account:
    user: str
    salt: bytes
    hash: bytes
    n: int = SCRYPT["n"]
    r: int = SCRYPT["r"]
    p: int = SCRYPT["p"]

    @classmethod
    def create(cls, user: str, password: str) -> "Account":
        salt = secrets.token_bytes(16)
        return cls(user, salt, _hash(password, salt, **SCRYPT))

    def verify(self, user: str, password: str) -> bool:
        # hash even when the user is wrong, so the answer takes as long either way
        ok_hash = secrets.compare_digest(_hash(password, self.salt, self.n, self.r, self.p), self.hash)
        ok_user = secrets.compare_digest(user.encode(), self.user.encode())
        return ok_user and ok_hash

    def save(self, path: Path) -> None:
        data = {"user": self.user, "salt": self.salt.hex(), "hash": self.hash.hex(),
                "n": self.n, "r": self.r, "p": self.p}
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.write("\n")
        os.chmod(tmp, 0o600)
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Account":
        if not path.exists():
            raise AccountError("The web UI has no account yet. Set one with:  wr webui --set-password")
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            return cls(d["user"], bytes.fromhex(d["salt"]), bytes.fromhex(d["hash"]),
                       int(d["n"]), int(d["r"]), int(d["p"]))
        except (ValueError, KeyError, TypeError) as e:
            raise AccountError(f"{path} is damaged ({e}). Set the account again: wr webui --set-password") from e


def check_user(user: str) -> None:
    if not user or ":" in user:
        raise AccountError("The username must not be empty or contain ':'.")


def check_new_account(user: str, password: str) -> None:
    check_user(user)
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use at least {MIN_PASSWORD} characters.")


def set_password_interactive(path: Path, ask: Callable[[str], str] | None = None,
                             ask_secret: Callable[[str], str] | None = None) -> Account:
    """Ask for a username and a password (twice) and save the account."""
    ask = ask or input
    ask_secret = ask_secret or getpass.getpass
    current = None
    if path.exists():
        try:
            current = Account.load(path).user
        except AccountError:
            pass
    user = ask(f"Username{f' [{current}]' if current else ''}: ").strip() or (current or "")
    check_user(user)
    password = ask_secret("Password: ")
    check_new_account(user, password)
    if ask_secret("Again: ") != password:
        raise AccountError("The passwords don't match.")
    account = Account.create(user, password)
    account.save(path)
    return account


def parse_basic(header: str) -> tuple[str, str] | None:
    """`Basic base64(user:password)` → (user, password), or None."""
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not value:
        return None
    try:
        user, sep, password = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")
    except (binascii.Error, ValueError):
        return None
    return (user, password) if sep else None


def is_local(req: Request) -> bool:
    """A request from this computer, addressed to it by a loopback name. The Host check keeps a
    web page from reaching the setup form through DNS rebinding (its own name pointed at 127.0.0.1);
    the Origin check, any other site posting to it."""
    client = req.client.host if req.client else ""
    if not (client.startswith("127.") or client in ("::1", "::ffff:127.0.0.1")):
        return False
    host = req.headers.get("host", "")
    name = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0]
    if name not in _LOOPBACK_HOSTS:
        return False
    origin = req.headers.get("origin")
    return origin is None or urlparse(origin).netloc == host


class BasicAuth:
    """ASGI middleware: every HTTP request needs the account's login. With no account yet
    (`account` None), only the setup form is served, and only to this computer (is_local);
    the account it creates is saved to `save_to` and used from then on."""

    def __init__(self, app: ASGIApp, account: Account | None, save_to: Path | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.app, self.account, self.save_to, self.clock = app, account, save_to, clock
        self._accepted: set[bytes] = set()             # SHA-256 of Authorization headers that passed
        self._failures: dict[str, deque[float]] = {}   # client address → times of recent failures

    def _recent_failures(self, addr: str) -> deque[float]:
        q = self._failures.setdefault(addr, deque())
        while q and self.clock() - q[0] > FAILURE_WINDOW:
            q.popleft()
        if not q:
            del self._failures[addr]
            return deque()
        return q

    async def _check(self, header: str) -> bool:
        key = hashlib.sha256(header.encode()).digest()
        if key in self._accepted:
            return True
        creds = parse_basic(header)
        if creds is None:
            return False
        # scrypt takes ~50 ms: keep it off the event loop
        if await asyncio.to_thread(self.account.verify, *creds):
            self._accepted.add(key)
            return True
        return False

    async def _setup(self, req: Request) -> Response:
        """No account yet: the form for this computer, a refusal for anyone else."""
        nostore = {"Cache-Control": "no-store"}
        if not is_local(req):
            if req.method == "POST" or req.url.path.startswith("/api/"):
                return JSONResponse({"error": "the web UI has no account yet"}, status_code=403, headers=nostore)
            return HTMLResponse(SETUP_ELSEWHERE_PAGE, status_code=403, headers=nostore)
        if req.method == "POST" and req.url.path == "/api/setup":
            if not req.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"error": "JSON only"}, status_code=415, headers=nostore)
            raw = await req.body()
            try:
                b = json.loads(raw) if len(raw) <= 10_000 else None
                user, password = str(b["user"]).strip(), str(b["password"])
            except (ValueError, TypeError, KeyError):
                return JSONResponse({"error": "bad request"}, status_code=400, headers=nostore)
            try:
                check_new_account(user, password)
            except AccountError as e:
                return JSONResponse({"error": str(e)}, status_code=400, headers=nostore)
            if self.account is not None:  # another tab got there first
                return JSONResponse({"error": "the account exists already"}, status_code=409, headers=nostore)
            account = await asyncio.to_thread(Account.create, user, password)
            if self.account is not None:
                return JSONResponse({"error": "the account exists already"}, status_code=409, headers=nostore)
            if self.save_to is not None:
                account.save(self.save_to)
            self.account = account
            return JSONResponse({"created": True, "user": user}, headers=nostore)
        if req.method == "GET" and req.url.path == "/":
            return HTMLResponse(SETUP_PAGE, headers=nostore)
        return JSONResponse({"error": "the web UI has no account yet: open / to create it"},
                            status_code=503, headers=nostore)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope, receive)
        if self.account is None:
            resp: Response = await self._setup(req)
            return await resp(scope, receive, send)
        addr = req.client.host if req.client else "?"
        header = req.headers.get("authorization", "")
        failures = self._recent_failures(addr)
        if len(failures) >= MAX_FAILURES:
            wait = int(FAILURE_WINDOW - (self.clock() - failures[0])) + 1
            resp = JSONResponse({"error": "Too many wrong logins. Try again later."},
                                          status_code=429, headers={"Retry-After": str(wait)})
            return await resp(scope, receive, send)
        if header and await self._check(header):
            return await self.app(scope, receive, send)
        if header:  # no header is just the browser's first try, before it asks for the login
            self._failures.setdefault(addr, deque()).append(self.clock())
        challenge = {"WWW-Authenticate": f'Basic realm="{REALM}", charset="UTF-8"', "Cache-Control": "no-store"}
        if req.method == "POST":
            resp = JSONResponse({"error": "not authorised"}, status_code=401, headers=challenge)
        else:
            resp = HTMLResponse(UNAUTHORISED_PAGE, status_code=401, headers=challenge)
        await resp(scope, receive, send)
