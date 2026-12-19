"""The web UI's HTTP API, over a real socket with the stdlib client.
Jobs run as real `wr …` subprocesses against the temp project_dir, with the fake agents."""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import os
import signal
import stat
import threading
import time
from pathlib import Path

import pytest

from conftest import PROJECT, SESSION
from wroom.webui import auth
from wroom.webui import server as webui

USER, PASSWORD = "showrunner", "correct horse"
ACCOUNT = auth.Account.create(USER, PASSWORD)  # made once: scrypt is slow on purpose


def basic(user: str = USER, password: str = PASSWORD) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


LOGIN = {"Authorization": basic()}
P = f"/api/projects/{PROJECT}"  # the sample project's API


class Client:
    def __init__(self, port: int, authed: bool = True, login: str | None = None):
        self.port, self.authed, self.login = port, authed, login or basic()

    def request(self, method: str, path: str, body: object = None, headers: dict | None = None,
                ctype: str = "application/json") -> tuple[int, dict, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if self.authed:
            h.setdefault("Authorization", self.login)
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h["Content-Type"] = ctype
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        conn.close()
        return out

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def get_json(self, path: str) -> tuple[int, dict]:
        code, _, body = self.get(path)
        return code, json.loads(body)

    def post(self, path: str, body: object = None, **kw) -> tuple[int, dict]:
        code, _, out = self.request("POST", path, {} if body is None else body, **kw)
        return code, json.loads(out)


_LOOPS: dict[int, asyncio.AbstractEventLoop] = {}
_SERVERS: dict[int, tuple] = {}  # id(app) -> (server, thread)


def on_loop(app, fn):
    """Run `fn()` on the server's event loop and return its result: the job is not thread-safe."""
    async def call():
        return fn()
    return asyncio.run_coroutine_threadsafe(call(), _LOOPS[id(app)]).result(timeout=10)


@pytest.fixture
def ui(config, monkeypatch):
    """A running uvicorn server on a free port, on its own loop in a thread: (app, client)."""
    yield from _serve(config, monkeypatch, ACCOUNT)


@pytest.fixture
def setup_ui(config, monkeypatch):
    """The server with no account yet (setup mode); the client sends no login."""
    for app, c in _serve(config, monkeypatch, webui.NO_ACCOUNT):
        c.authed = False
        yield app, c


def _serve(config, monkeypatch, account):
    monkeypatch.setenv("AUTO_TRANSLATE", "0")
    server, sock, app = webui.make_server(config, "127.0.0.1", 0, account=account)
    loop = asyncio.new_event_loop()
    _LOOPS[id(app)] = loop
    t = threading.Thread(target=lambda: loop.run_until_complete(server.serve(sockets=[sock])), daemon=True)
    t.start()
    end = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < end, "server did not start"
        time.sleep(0.01)
    _SERVERS[id(app)] = (server, t)
    yield app, Client(sock.getsockname()[1])
    del _SERVERS[id(app)]
    server.should_exit = True  # the lifespan stops a running job
    t.join(timeout=10)
    loop.close()
    sock.close()
    del _LOOPS[id(app)]


def wait_for_job(app, timeout: float = 30.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st, _, _ = app.job.snapshot()
        if st["id"] and not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


# --- access: HTTP Basic auth -------------------------------------------------------------------

def test_requests_without_the_login_are_refused(ui):
    _, c = ui
    anon = Client(c.port, authed=False)
    code, headers, body = anon.get("/")
    assert code == 401 and b"wr webui --set-password" in body
    assert headers["www-authenticate"].startswith('Basic realm="Writers')  # makes the browser ask
    assert anon.get(f"{P}/sessions")[0] == 401
    assert anon.get("/api/events")[0] == 401
    code, body = anon.post(f"{P}/run", {"topic": "x"})
    assert code == 401 and body == {"error": "not authorised"}


@pytest.mark.parametrize("login", [basic(password="wrong"), basic(user="someone"), basic("", ""),
                                   "Basic !!!", "Bearer abc", "Basic " + base64.b64encode(b"nocolon").decode()])
def test_wrong_logins_are_refused(ui, login):
    _, c = ui
    assert Client(c.port, login=login).get("/api/state")[0] == 401


def test_the_right_login_works_everywhere(ui):
    _, c = ui
    assert c.get("/")[0] == 200
    assert c.get("/ui/vendor/marked.umd.js")[0] == 200
    assert c.get_json("/api/state")[0] == 200


def test_a_checked_login_is_remembered(ui, monkeypatch):
    _, c = ui
    calls = []
    real = auth.Account.verify
    monkeypatch.setattr(auth.Account, "verify", lambda self, u, p: calls.append(u) or real(self, u, p))
    for _ in range(3):
        assert c.get_json("/api/state")[0] == 200
    assert calls == [USER]  # scrypt ran once, not per request


def test_too_many_wrong_logins_block_the_address(ui):
    _, c = ui
    wrong = Client(c.port, login=basic(password="guess"))
    for _ in range(auth.MAX_FAILURES):
        assert wrong.get("/api/state")[0] == 401
    code, headers, _ = c.get("/api/state")  # even the right login, for now
    assert code == 429 and int(headers["retry-after"]) > 0


def test_failures_expire(config):
    now = [1000.0]
    mw = auth.BasicAuth(app=None, account=ACCOUNT, clock=lambda: now[0])
    for _ in range(auth.MAX_FAILURES):
        mw._failures.setdefault("1.2.3.4", __import__("collections").deque()).append(now[0])
    assert len(mw._recent_failures("1.2.3.4")) == auth.MAX_FAILURES
    now[0] += auth.FAILURE_WINDOW + 1
    assert len(mw._recent_failures("1.2.3.4")) == 0 and "1.2.3.4" not in mw._failures


def test_cross_site_posts_are_refused(started):
    c, calls = started
    code, body = c.post(f"{P}/translate", {"file": SESSION}, headers={"Origin": "http://evil.example"})
    assert code == 403 and calls == []
    assert c.post(f"{P}/translate", {"file": SESSION}, headers={"Origin": f"http://127.0.0.1:{c.port}"})[0] == 200
    assert len(calls) == 1


# --- the account file --------------------------------------------------------------------------

def test_account_is_saved_hashed_and_private(tmp_path):
    path = tmp_path / ".webui-auth"
    auth.Account.create("me", "s3cret-pass").save(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "s3cret-pass" not in path.read_text()
    a = auth.Account.load(path)
    assert a.verify("me", "s3cret-pass")
    assert not a.verify("me", "s3cret-pasS") and not a.verify("you", "s3cret-pass")


def test_missing_or_damaged_account(tmp_path):
    path = tmp_path / ".webui-auth"
    with pytest.raises(auth.AccountError, match="--set-password"):
        auth.Account.load(path)
    path.write_text("{not json")
    with pytest.raises(auth.AccountError, match="damaged"):
        auth.Account.load(path)


def test_server_loads_the_saved_account(config):
    assert not config.webui_auth_file.exists()
    _, sock, app = webui.make_server(config, "127.0.0.1", 0)
    sock.close()
    assert app.account is None  # no account yet: setup mode
    auth.Account.create("me", "long enough").save(config.webui_auth_file)
    _, sock, app = webui.make_server(config, "127.0.0.1", 0)
    sock.close()
    assert app.account.user == "me"


def test_a_damaged_account_file_stops_the_server(config):
    config.webui_auth_file.write_text("{not json")
    with pytest.raises(auth.AccountError, match="damaged"):
        webui.make_server(config, "127.0.0.1", 0)


def _answers(*values):
    it = iter(values)
    return lambda prompt: next(it)


def test_set_password(tmp_path):
    path = tmp_path / ".webui-auth"
    a = auth.set_password_interactive(path, ask=_answers("me"), ask_secret=_answers("long enough", "long enough"))
    assert a.user == "me" and auth.Account.load(path).verify("me", "long enough")
    # an empty username keeps the current one
    auth.set_password_interactive(path, ask=_answers(""), ask_secret=_answers("another one", "another one"))
    assert auth.Account.load(path).verify("me", "another one")


@pytest.mark.parametrize("user, pw1, pw2, error", [
    ("me", "short", "short", "at least"),
    ("me", "long enough", "different!", "don't match"),
    ("", "long enough", "long enough", "username"),
    ("a:b", "long enough", "long enough", "username"),
])
def test_set_password_refuses(tmp_path, user, pw1, pw2, error):
    path = tmp_path / ".webui-auth"
    with pytest.raises(auth.AccountError, match=error):
        auth.set_password_interactive(path, ask=_answers(user), ask_secret=_answers(pw1, pw2))
    assert not path.exists()


def test_set_password_from_the_cli(run_wr, project_dir, monkeypatch):
    monkeypatch.setattr("builtins.input", _answers("me"))
    monkeypatch.setattr(auth.getpass, "getpass", _answers("long enough", "long enough"))
    r = run_wr("webui", "--set-password")  # with --set-password it never serves
    assert r.code == 0 and "Saved" in r.out
    assert auth.Account.load(project_dir.parent.parent / ".webui-auth").verify("me", "long enough")


def test_post_accepts_only_json(ui):
    _, c = ui
    code, body = c.post(f"{P}/run", b"topic=x", ctype="application/x-www-form-urlencoded")
    assert code == 415
    assert c.post(f"{P}/run", b"not json")[0] == 400
    assert c.post(f"{P}/run", b"[1, 2]")[0] == 400


# --- static files ------------------------------------------------------------------------------

def test_serves_the_page_and_its_vendor_script(ui):
    _, c = ui
    code, headers, body = c.get("/")
    assert code == 200 and headers["content-type"].startswith("text/html") and b"/ui/vendor/marked.umd.js" in body
    code, headers, _ = c.get("/ui/vendor/marked.umd.js")
    assert code == 200 and headers["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("path", ["/ui/../server.py", "/ui/%2e%2e/server.py", "/ui/nope.js", "/nope"])
def test_nothing_outside_static_is_served(ui, path):
    _, c = ui
    assert c.get(path)[0] == 404


# --- reading sessions --------------------------------------------------------------------------

def test_sessions_lists_english_sessions_only(ui):
    _, c = ui
    code, d = c.get_json(f"{P}/sessions")
    assert code == 200
    files = [s["file"] for s in d["sessions"]]
    assert files == [SESSION]
    s = d["sessions"][0]
    assert s["title"] and s["rounds"] == 5 and s["translations"] == ["tr"] and s["has_synthesis"]
    p = d["project"]
    assert (p["slug"], p["name"], p["languages"]) == ("lantern-coast", "Lantern Coast", [{"code": "tr", "name": "Turkish"}])
    assert (p["lead"]["name"], p["critic"]["name"], p["critic"]["agent"]) == ("Claude", "Gemini", "gemini")


def test_session_detail_has_both_languages_and_the_synthesis(ui):
    _, c = ui
    code, d = c.get_json(f"{P}/session?file={SESSION}")
    assert code == 200
    assert d["en"].startswith("# Session:") and set(d["translations"]) == {"tr"}
    en, tr = d["synthesis"]["en"], d["synthesis"]["tr"]
    assert en["proposals"] and en["questions"] and en["blocks"]
    assert en["locked"] == [False] * len(en["proposals"])
    assert len(tr["proposals"]) == len(en["proposals"])
    assert all(set(b) == {"title", "text", "items"} for b in en["blocks"])


@pytest.mark.parametrize("name", ["", "../DECISIONS.md", "nope.md", "a/b.md", "README.md/"])
def test_session_detail_rejects_bad_names(ui, name):
    _, c = ui
    assert c.get_json(f"{P}/session?file={name}")[0] == 404


def test_decisions_endpoint(ui, project_dir):
    _, c = ui
    code, d = c.get_json(f"{P}/decisions")
    assert code == 200 and d["text"] == (project_dir / "DECISIONS.md").read_text(encoding="utf-8")


# --- locking a decision ------------------------------------------------------------------------

def test_lock_decision_appends_and_refuses_duplicates(ui, project_dir):
    app, c = ui
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    proposal = d["synthesis"]["en"]["proposals"][0]
    before = app.job.files_version
    code, r = c.post(f"{P}/decision", {"file": SESSION, "text": proposal})
    assert code == 200 and r["id"].startswith("D-")
    text = (project_dir / "DECISIONS.md").read_text(encoding="utf-8")
    assert f"- **{r['id']}** · " in text and f"· {proposal} · (discussion/{SESSION})" in text
    assert app.job.files_version > before
    assert c.post(f"{P}/decision", {"file": SESSION, "text": proposal}) == (409, {"error": "already locked"})
    assert c.post(f"{P}/decision", {"file": SESSION, "text": "  "})[0] == 409
    assert c.post(f"{P}/decision", {"file": "../x.md", "text": "x"})[0] == 404
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    assert d["synthesis"]["en"]["locked"][0] is True


# --- audio -------------------------------------------------------------------------------------

def test_audio_is_listed_and_served_with_ranges(ui, project_dir):
    _, c = ui
    audio = project_dir / "discussion" / "audio"
    audio.mkdir()
    stem = SESSION.removesuffix(".md")
    (audio / f"{stem}.tr.summary.edge.mp3").write_bytes(b"0123456789")
    (audio / f"{stem}.en.piper.m4a").write_bytes(b"abc")
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    by_name = {a["name"]: a for a in d["audio"]}
    a = by_name[f"{stem}.tr.summary.edge.mp3"]
    assert (a["lang"], a["summary"], a["sample"], a["engine"]) == ("tr", True, False, "edge")
    b = by_name[f"{stem}.en.piper.m4a"]
    assert (b["lang"], b["summary"], b["engine"]) == ("en", False, "piper")

    code, headers, body = c.get(a["url"])
    assert code == 200 and body == b"0123456789" and headers["content-type"] == "audio/mpeg"
    code, headers, body = c.get(a["url"], headers={"Range": "bytes=2-5"})
    assert code == 206 and body == b"2345" and headers["content-range"] == "bytes 2-5/10"
    code, _, body = c.get(a["url"], headers={"Range": "bytes=-3"})
    assert code == 206 and body == b"789"
    assert c.get(a["url"], headers={"Range": "bytes=20-"})[0] == 416
    assert c.get("/audio/..%2FDECISIONS.md")[0] == 404


def test_clips_are_listed_in_playlist_order_and_served(ui, project_dir):
    _, c = ui
    stem = SESSION.removesuffix(".md")
    folder = project_dir / "discussion" / "audio" / stem / "tr.edge"
    folder.mkdir(parents=True)
    listed = [{"title": "Oturum", "kind": "opening", "stem": "01-oturum.aaaaaaaaaa"},
              {"title": "Claude — 1. tur", "kind": "Claude", "stem": "02-claude-1-tur.bbbbbbbbbb"},
              {"title": "Özet", "kind": "synthesis", "stem": "03-ozet.cccccccccc"}]
    (folder / "playlist.json").write_text(json.dumps({"clips": listed}))
    (folder / "03-ozet.cccccccccc.mp3").write_bytes(b"summary")
    (folder / "01-oturum.aaaaaaaaaa.mp3").write_bytes(b"opening")  # part 2 is not recorded yet
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    [pl] = d["playlists"]
    assert (pl["lang"], pl["engine"], pl["total"]) == ("tr", "edge", 3)
    assert [(x["n"], x["title"], x["kind"], x["key"]) for x in pl["clips"]] == [
        (1, "Oturum", "opening", "aaaaaaaaaa"), (3, "Özet", "synthesis", "cccccccccc")]
    assert d["audio"] == []  # the clip folder is not a single file
    code, headers, body = c.get(pl["clips"][1]["url"])
    assert code == 200 and body == b"summary" and headers["content-type"] == "audio/mpeg"
    assert pl["clips"][1]["url"] == f"{P}/audio/{stem}/tr.edge/03-ozet.cccccccccc.mp3"
    assert c.get(f"{P}/audio/{stem}/tr.edge/playlist.json")[0] == 404           # not audio
    assert c.get(f"{P}/audio/{stem}/../../{SESSION}")[0] == 404
    assert c.get(f"{P}/audio/{stem}/tr.edge/..%2F..%2F..%2FDECISIONS.md")[0] == 404
    assert c.get(f"{P}/audio/x/y/z/03-ozet.cccccccccc.mp3")[0] == 404


# --- jobs --------------------------------------------------------------------------------------

def test_run_starts_a_room_and_reports_the_session(ui, project_dir, fake_agents):
    app, c = ui
    assert c.post(f"{P}/run", {"topic": "  ", "rounds": 1})[0] == 400
    code, r = c.post(f"{P}/run", {"topic": "Web test", "rounds": 1})
    assert code == 200 and r["started"] is True
    st = wait_for_job(app)
    assert st["exit"] == 0 and st["kind"] == "session" and st["label"] == "New session: Web test"
    new = [p for p in (project_dir / "discussion").glob("*web-test.md")]
    assert len(new) == 1
    text = new[0].read_text(encoding="utf-8")
    assert "### Claude — round 1" in text and "## Synthesis" in text
    # the agents ran in the temp project_dir, not the real one
    assert {Path(call["cwd"]) for call in fake_agents.calls()} == {project_dir.resolve()}
    code, d = c.get_json("/api/state")
    assert d["job"]["exit"] == 0 and d["log"] and not any("\x1b" in line for line in d["log"])


def test_one_job_at_a_time_the_rest_wait_and_stop_kills_it(ui, monkeypatch, project_dir):
    app, c = ui
    monkeypatch.setenv("FAKE_AGENT_SLEEP", "30")
    code, first = c.post(f"{P}/run", {"topic": "slow", "rounds": 1})
    assert code == 200 and first["started"]
    code, tr = c.post(f"{P}/translate", {"file": SESSION})
    assert code == 200 and tr["queued"] == 1
    assert c.post(f"{P}/translate", {"file": SESSION}) == (409, {"error": webui.DUPLICATE})
    assert c.post(f"{P}/run", {"topic": "slow", "rounds": 1}) == (409, {"error": webui.DUPLICATE})
    code, ls = c.post(f"{P}/listen", {"file": SESSION})
    assert code == 200 and ls["queued"] == 2
    _, d = c.get_json("/api/state")
    assert [(q["id"], q["kind"], q["project"], q["file"]) for q in d["job"]["queue"]] == [
        (tr["id"], "translate", PROJECT, SESSION), (ls["id"], "audio", PROJECT, SESSION)]
    assert c.post("/api/cancel", {"id": ls["id"]}) == (200, {"cancelled": True})
    assert c.post("/api/cancel", {"id": ls["id"]}) == (200, {"cancelled": False})

    time.sleep(0.5)  # let the agent start
    pid = app.job.proc.pid
    monkeypatch.delenv("FAKE_AGENT_SLEEP")  # the waiting job gets the environment when it starts
    assert c.post("/api/stop") == (200, {"stopped": True})
    end = time.monotonic() + 20  # the stopped job ends, then the waiting one runs
    while not (app.job.state["id"] == tr["id"] and not app.job.state["running"]):
        assert time.monotonic() < end, "the waiting job did not run"
        time.sleep(0.05)
    with pytest.raises(ProcessLookupError):  # nothing left in the first job's process group
        os.killpg(pid, 0)
    _, d = c.get_json("/api/state")
    assert d["job"]["kind"] == "translate" and d["job"]["exit"] == 0 and d["job"]["queue"] == []
    assert c.post("/api/stop") == (200, {"stopped": False})
    # both are in the history, newest first, the first one marked stopped
    _, h = c.get_json("/api/jobs")
    assert [(e["kind"], e["exit"] == 0, e["stopped"]) for e in h["jobs"]] == [("translate", True, False),
                                                                             ("session", False, True)]
    code, _, body = c.get(f"/api/jobs/{h['jobs'][1]['log']}")
    assert code == 200 and "Stopped from the web UI" in body.decode()


@pytest.fixture
def started(ui, monkeypatch):
    """Record the jobs the API would start instead of running them."""
    app, c = ui
    calls: list[tuple] = []
    async def submit(*a):
        calls.append(a)
        return {"started": True}
    monkeypatch.setattr(app.job, "submit", submit)
    return c, calls


def _wr_args(argv: list[str]) -> list[str]:
    assert argv[1:3] == ["-m", "wroom.cli"]
    return argv[3:]


def test_job_commands(started):
    c, calls = started
    c.post(f"{P}/run", {"topic": "-dash topic", "rounds": 99, "critic_first": True})
    c.post(f"{P}/resume", {"file": SESSION, "rounds": "x", "note": "-- answer: yes"})
    c.post(f"{P}/resume", {"file": SESSION, "rounds": 0})
    c.post(f"{P}/listen", {"file": SESSION, "lang": "tr", "engine": "evil", "summary": True})
    c.post(f"{P}/translate", {"file": SESSION})
    c.post(f"{P}/update-bible", {"focus": "-factions"})
    c.post(f"{P}/update-bible", {})
    assert {proj for _, _, _, proj, _ in calls} == {PROJECT}
    assert [(k, _wr_args(a), f) for k, label, a, proj, f in calls] == [
        ("session", ["session", "--critic-first", "--", "-dash topic", "10"], None),
        ("resume", ["resume", "--", SESSION, "2", "-- answer: yes"], SESSION),
        ("resume", ["resume", "--", SESSION, "1"], SESSION),
        ("audio", ["listen", "--lang", "tr", "--engine", "auto", "--summary", "--", SESSION], SESSION),
        ("translate", ["translate", "--", SESSION], SESSION),
        ("bible", ["bible", "--", "-factions"], None),
        ("bible", ["bible"], None),
    ]


@pytest.mark.parametrize("path", [f"{P}/resume", f"{P}/listen", f"{P}/translate"])
def test_job_commands_need_an_existing_session(started, path):
    c, calls = started
    assert c.post(path, {"file": "../../etc/passwd"})[0] == 404
    assert c.post(path, {"file": "nope.md"})[0] == 404
    assert calls == []


def test_job_commands_parse_with_the_cli(started):
    """What the server builds is what `wr` accepts, even with arguments that look like flags."""
    from wroom.cli import build_parser
    c, calls = started
    c.post(f"{P}/run", {"topic": "-x", "rounds": 3})
    c.post(f"{P}/resume", {"file": SESSION, "rounds": 2, "note": "--rounds 9"})
    room, resume = (build_parser().parse_args(_wr_args(a)) for _, _, a, _, _ in calls)
    assert (room.topic, room.rounds) == ("-x", 3)
    assert (resume.file, resume.rounds, resume.note) == (SESSION, 2, "--rounds 9")


# --- server-sent events ------------------------------------------------------------------------

def _read_events(resp, n: int) -> list[tuple[str, dict]]:
    out, ev = [], None
    while len(out) < n:
        line = resp.fp.readline().decode().rstrip("\n")
        if line.startswith("event: "):
            ev = line[7:]
        elif line.startswith("data: "):
            out.append((ev, json.loads(line[6:])))
    return out


def test_events_send_state_then_log_from_the_start(ui):
    app, c = ui
    def finished_job():  # a finished job with some output, as a late joiner would find it
        app.job.state.update(id=3, running=False, label="done")
        app.job.log[:] = ["one", "two"]
        app.job.bump()
    on_loop(app, finished_job)
    conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=10)
    conn.request("GET", "/api/events", headers=LOGIN)
    resp = conn.getresponse()
    assert resp.status == 200 and resp.getheader("Content-Type").startswith("text/event-stream")
    (e1, state), (e2, log) = _read_events(resp, 2)
    assert e1 == "state" and state["id"] == 3
    assert e2 == "log" and log == {"from": 0, "lines": ["one", "two"]}

    def more_output():
        app.job.log.append("three")
        app.job.bump(files=True)
    on_loop(app, more_output)
    events = dict(_read_events(resp, 3))
    assert events["log"] == {"from": 2, "lines": ["three"]}
    assert "files" in events
    conn.close()


def _open_events(port: int):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/api/events", headers=LOGIN)
    resp = conn.getresponse()
    _read_events(resp, 1)  # the first state
    return conn, resp


# --- shutting down -----------------------------------------------------------------------------

def test_ctrl_c_ends_open_event_streams_and_stops_the_job(ui, monkeypatch):
    app, c = ui
    server, thread = _SERVERS[id(app)]
    monkeypatch.setenv("FAKE_AGENT_SLEEP", "30")
    assert c.post(f"{P}/run", {"topic": "slow", "rounds": 1})[0] == 200
    time.sleep(0.5)  # let the agent start
    pid = app.job.proc.pid
    conn, resp = _open_events(c.port)

    t0 = time.monotonic()
    server.handle_exit(signal.SIGINT, None)  # what uvicorn does on Ctrl+C
    # _read_events reads the raw chunked body, so wait for its last chunk the same way
    while (line := resp.fp.readline()) not in (b"0\r\n", b""):
        pass
    assert line == b"0\r\n", "the server should end the stream, not drop the connection"
    assert time.monotonic() - t0 < 1.5, "the stream should end before uvicorn's graceful-shutdown timeout"
    conn.close()
    thread.join(timeout=10)
    assert not thread.is_alive()
    with pytest.raises(ProcessLookupError):  # the lifespan stopped the job's whole process group
        os.killpg(pid, 0)
    assert app.job.state["running"] is False and app.job.state["exit"] != 0


# --- first run: creating the account in the browser --------------------------------------------

def test_setup_mode_offers_the_form_to_this_computer(setup_ui, config):
    app, c = setup_ui
    code, _, body = c.get("/")
    assert code == 200 and b"Create the account" in body
    assert c.get("/api/state")[0] == 503 and c.get(f"{P}/sessions")[0] == 503
    assert c.post(f"{P}/run", {"topic": "x"})[0] == 503
    assert c.post("/api/setup", {"user": "me", "password": "short"})[0] == 400
    assert c.post("/api/setup", {"user": "a:b", "password": "long enough"})[0] == 400
    assert c.post("/api/setup", b"user=me", ctype="application/x-www-form-urlencoded")[0] == 415
    assert not config.webui_auth_file.exists()

    assert c.post("/api/setup", {"user": "me", "password": "long enough"}) == (200, {"created": True, "user": "me"})
    assert auth.Account.load(config.webui_auth_file).verify("me", "long enough")
    assert stat.S_IMODE(config.webui_auth_file.stat().st_mode) == 0o600
    # from now on the login is needed, and the form is gone
    assert c.get("/api/state")[0] == 401
    assert c.post("/api/setup", {"user": "evil", "password": "long enough"})[0] == 401
    assert Client(c.port, login=basic("me", "long enough")).get_json("/api/state")[0] == 200


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example"},                     # DNS rebinding: another name pointed at this computer
    {"Host": "192.168.1.20:8787"},                # another device would address it this way
    {"Origin": "http://evil.example"},            # another site posting from this computer's browser
])
def test_setup_is_refused_unless_it_comes_from_this_computer(setup_ui, config, headers):
    _, c = setup_ui
    code, _, body = c.get("/", headers=headers)
    assert code == 403 and b"wr webui --set-password" in body
    assert c.post("/api/setup", {"user": "me", "password": "long enough"}, headers=headers)[0] == 403
    assert not config.webui_auth_file.exists()


@pytest.mark.parametrize("client, host, local", [
    ("127.0.0.1", "localhost:8787", True),
    ("::1", "[::1]:8787", True),
    ("127.0.0.1", "127.0.0.1", True),
    ("192.168.1.5", "localhost:8787", False),
    ("127.0.0.1", "mac.local:8787", False),
])
def test_is_local(client, host, local):
    from starlette.requests import Request
    req = Request({"type": "http", "method": "GET", "path": "/", "headers": [(b"host", host.encode())],
                   "client": (client, 50000)})
    assert auth.is_local(req) is local


# --- projects ----------------------------------------------------------------------------------

def test_projects_are_listed_with_the_choices_for_a_new_one(ui):
    _, c = ui
    code, d = c.get_json("/api/projects")
    assert code == 200 and d["default"] == PROJECT
    assert [(p["slug"], p["name"]) for p in d["projects"]] == [(PROJECT, "Lantern Coast")]
    assert d["projects"][0]["sessions"] == 1
    assert {"code": "tr", "name": "Turkish"} in d["languages"] and all(l["code"] != "en" for l in d["languages"])
    assert {a["agent"]: a["can_lead"] for a in d["agents"]} == {"claude": True, "gemini": False, "codex": True}


def test_new_project_then_its_brief(ui, home):
    app, c = ui
    before = app.job.files_version
    code, r = c.post("/api/projects", {"name": " The  Lantern Coast ", "languages": ["de"],
                                       "lead": "codex", "critic": "claude"})
    assert (code, r) == (200, {"slug": "the-lantern-coast"})
    assert app.job.files_version > before  # every browser reloads its project list
    folder = home / "projects" / "the-lantern-coast"
    assert (folder / "glossary-de.md").is_file()
    _, d = c.get_json("/api/projects")
    assert [p["slug"] for p in d["projects"]] == ["lantern-coast", "the-lantern-coast"]

    new = "/api/projects/the-lantern-coast"
    code, d = c.get_json(f"{new}/sessions")
    assert code == 200 and d["sessions"] == []
    pr = d["project"]
    assert (pr["name"], pr["lead"]["name"], pr["critic"]["name"]) == ("The Lantern Coast", "Codex", "Claude")
    assert pr["languages"] == [{"code": "de", "name": "German"}]

    code, d = c.get_json(f"{new}/brief")
    assert code == 200 and d["text"].startswith("# Creative Brief: The Lantern Coast")
    code, r = c.post(f"{new}/brief", {"text": "# Brief\n\nA valley of iron."})
    assert code == 200 and r["saved"] and r["text"] == "# Brief\n\nA valley of iron.\n"
    assert (folder / "BRIEF.md").read_text(encoding="utf-8") == "# Brief\n\nA valley of iron.\n"
    assert c.post(f"{new}/brief", {"text": None})[0] == 400
    assert c.post(f"{new}/brief", {"text": "x"}, headers={"Origin": "http://evil.example"})[0] == 403
    # the sample project is untouched
    assert (home / "projects" / PROJECT / "BRIEF.md").read_text(encoding="utf-8") != "# Brief\n\nA valley of iron.\n"


@pytest.mark.parametrize("body, error", [
    ({"name": "  "}, "name"),
    ({"name": "Lantern Coast"}, "already exists"),
    ({"name": "X", "slug": "Bad Slug"}, "folder name"),
    ({"name": "X", "languages": ["en"]}, "English"),
    ({"name": "X", "languages": ["xx"]}, "doesn't know"),
    ({"name": "X", "languages": "tr"}, "list"),
    ({"name": "X", "lead": "gemini"}, "lead"),
    ({"name": "X", "lead": "claude", "critic": "claude"}, "different"),
])
def test_new_project_refusals(ui, home, body, error):
    _, c = ui
    code, r = c.post("/api/projects", body)
    assert code == 400 and error in r["error"]
    assert sorted(p.name for p in (home / "projects").iterdir()) == [PROJECT]


@pytest.mark.parametrize("path", ["/api/projects/nope/sessions", "/api/projects/nope/brief",
                                  "/api/projects/nope/session?file=" + SESSION, "/api/projects/nope/decisions"])
def test_unknown_projects_are_404(ui, path):
    _, c = ui
    assert c.get_json(path)[0] == 404


def test_actions_on_an_unknown_project_are_404(started):
    c, calls = started
    assert c.post("/api/projects/nope/run", {"topic": "x"})[0] == 404
    assert c.post("/api/projects/nope/translate", {"file": SESSION})[0] == 404
    assert c.get("/api/projects/nope/audio/x.mp3")[0] == 404
    assert calls == []


def test_a_job_runs_in_its_own_project(ui, home, fake_agents):
    app, c = ui
    c.post("/api/projects", {"name": "Second"})
    code, r = c.post("/api/projects/second/run", {"topic": "Elsewhere", "rounds": 1})
    assert code == 200 and r["started"]
    st = wait_for_job(app)
    assert st["exit"] == 0 and st["project"] == "second"
    second = home / "projects" / "second"
    assert len(list((second / "discussion").glob("*elsewhere.md"))) == 1
    assert not list((home / "projects" / PROJECT / "discussion").glob("*elsewhere.md"))
    assert {Path(call["cwd"]) for call in fake_agents.calls()} == {second.resolve()}
    _, d = c.get_json("/api/projects/second/sessions")
    assert [s["title"] for s in d["sessions"]] == ["Elsewhere"]


# --- canon: revoking and superseding decisions, answering open questions ----------------------

def _lock_two(c):
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    first, second = d["synthesis"]["en"]["proposals"][:2]
    assert c.post(f"{P}/decision", {"file": SESSION, "text": first})[1]["id"] == "D-001"
    assert c.post(f"{P}/decision", {"file": SESSION, "text": second})[1]["id"] == "D-002"
    return first, second


def test_decisions_are_listed_revoked_and_superseded(ui, project_dir):
    app, c = ui
    first, second = _lock_two(c)
    _, d = c.get_json(f"{P}/sessions")
    assert d["project"]["counts"]["decisions"] == 2
    before = app.job.files_version
    assert c.post(f"{P}/revoke", {"id": "D-001"}) == (200, {"id": "D-001"})
    assert app.job.files_version > before
    assert c.post(f"{P}/revoke", {"id": "D-001"}) == (409, {"error": "D-001 is already revoked"})
    assert c.post(f"{P}/supersede", {"id": "D-002", "text": "A better one."}) == (200, {"id": "D-003"})
    assert c.post(f"{P}/supersede", {"id": "D-009", "text": "x"})[0] == 409
    code, d = c.get_json(f"{P}/decisions")
    assert code == 200 and d["text"] == (project_dir / "DECISIONS.md").read_text(encoding="utf-8")
    assert [(x["id"], x["status"], x["superseded_by"]) for x in d["decisions"]] == [
        ("D-001", "revoked", None), ("D-002", "superseded", "D-003"), ("D-003", "active", None)]
    assert d["decisions"][0]["text"] == first and d["decisions"][2]["source"] == "supersedes D-002"
    _, s = c.get_json(f"{P}/session?file={SESSION}")
    assert s["synthesis"]["en"]["locked"][:2] == [False, False]  # struck through: no longer locked
    _, d = c.get_json(f"{P}/sessions")
    assert d["project"]["counts"]["decisions"] == 1


def test_open_questions_are_listed_answered_and_dismissed(ui, project_dir):
    app, c = ui
    code, d = c.get_json(f"{P}/questions")
    assert code == 200 and len(d["questions"]) == 9
    q = d["questions"][0]
    assert set(q) == {"id", "source", "text", "status", "answer", "date"} and q["source"] == f"discussion/{SESSION}"
    assert c.post(f"{P}/answer", {"id": 1, "answer": "Dark elegy."}) == (200, {"id": 1})
    assert c.post(f"{P}/dismiss", {"id": 2}) == (200, {"id": 2})
    assert c.post(f"{P}/answer", {"id": 1, "answer": "again"})[0] == 409
    assert c.post(f"{P}/answer", {"id": "1", "answer": "x"})[0] == 400
    assert c.post(f"{P}/answer", {"id": 3, "answer": " "})[0] == 409
    _, d = c.get_json(f"{P}/questions")
    assert [x["status"] for x in d["questions"][:3]] == ["answered", "dismissed", "open"]
    assert d["questions"][0]["answer"] == "Dark elegy."
    _, s = c.get_json(f"{P}/sessions")
    assert s["project"]["counts"]["questions"] == 7


def test_resume_with_answers_records_them_and_tells_the_room(started, project_dir):
    c, calls = started
    _, d = c.get_json(f"{P}/session?file={SESSION}")
    q1, q2 = d["synthesis"]["en"]["questions"][:2]
    code, _ = c.post(f"{P}/resume", {"file": SESSION, "rounds": 1, "note": "Darker.",
                                     "answers": [{"question": q1, "answer": "Yes, timeless."},
                                                 {"question": q2, "answer": ""}]})
    assert code == 200
    (kind, _, args, _, _), = calls
    assert _wr_args(args) == ["resume", "--", SESSION, "1",
                              f"Answers from the showrunner:\n- Q: {questions_clean(q1)}\n  A: Yes, timeless.\n\nDarker."]
    _, qs = c.get_json(f"{P}/questions")
    answered = [x for x in qs["questions"] if x["status"] == "answered"]
    assert [x["answer"] for x in answered] == ["Yes, timeless."] and answered[0]["text"] == questions_clean(q1)
    assert c.post(f"{P}/resume", {"file": SESSION, "answers": "nope"})[0] == 400


def questions_clean(text: str) -> str:
    from wroom.questions import clean
    return clean(text)


# --- the brief form -----------------------------------------------------------------------------

def test_brief_form_reads_and_writes_brief_md(ui, project_dir):
    _, c = ui
    path = project_dir / "BRIEF.md"
    original = path.read_text(encoding="utf-8")
    code, d = c.get_json(f"{P}/brief")
    assert code == 200 and d["text"] == original and d["type"] == {"key": "game", "name": "Game"}
    form = d["form"]
    assert (form["filled"], form["total"]) == (7, 9)
    by = {s["title"]: s for s in form["sections"]}
    assert by["References"]["value"] == "https://example.com/coastal-folklore Coastal folklore"  # the hint is not a value
    assert by["Genre & format"]["values"]["Perspective / camera"] == ""                # TBD is empty
    # sending the form back unchanged changes nothing
    assert c.post(f"{P}/brief", {"form": {"sections": form["sections"]}})[1]["text"] == original
    by["Genre & format"]["values"]["Perspective / camera"] = "Isometric"
    by["Hard rules (non-negotiables)"]["value"] = "No pay-to-win."
    by["One-line pitch"]["value"] = ""
    code, r = c.post(f"{P}/brief", {"form": {"sections": list(by.values())}})
    assert code == 200
    text = path.read_text(encoding="utf-8")
    assert text == original.replace("- Perspective / camera: TBD", "- Perspective / camera: Isometric") \
        .replace("## Hard rules (non-negotiables)\nTBD", "## Hard rules (non-negotiables)\nNo pay-to-win.") \
        .replace("A lighthouse keeper's adventure on a fog-bound archipelago.", "*What is it, in one sentence?*")
    assert r["form"]["filled"] == 7
    assert c.post(f"{P}/brief", {"form": {"sections": "x"}})[0] == 400


def test_brief_form_keeps_the_users_own_sections(ui, project_dir):
    _, c = ui
    path = project_dir / "BRIEF.md"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "## Tone & feel", "## Mood board\nLinks here.\n\n## Tone & feel"), encoding="utf-8")
    _, d = c.get_json(f"{P}/brief")
    custom = [s for s in d["form"]["sections"] if s["custom"]]
    assert [(s["title"], s["value"]) for s in custom] == [("Mood board", "Links here.")]
    custom[0]["value"] = "Links and pictures."
    c.post(f"{P}/brief", {"form": {"sections": d["form"]["sections"]}})
    assert "## Mood board\nLinks and pictures.\n\n## Tone & feel" in path.read_text(encoding="utf-8")


def test_dashboard_endpoint(ui):
    _, c = ui
    code, d = c.get_json(f"{P}/dashboard")
    assert code == 200 and d["steps"][0]["kind"] == "proposals" and len(d["plan"]) == 9
    assert c.get_json("/api/projects/nope/dashboard")[0] == 404


# --- job logs and history ----------------------------------------------------------------------

def test_a_finished_job_is_logged_on_disk_and_listed(ui, home):
    app, c = ui
    assert c.get_json("/api/jobs") == (200, {"jobs": []})
    code, r = c.post(f"{P}/translate", {"file": SESSION})
    assert code == 200 and r["started"]
    st = wait_for_job(app)
    assert st["exit"] == 0 and st["log"]
    _, d = c.get_json("/api/state")
    _, h = c.get_json("/api/jobs")
    [e] = h["jobs"]
    assert e["kind"] == "translate" and e["project"] == PROJECT and e["file"] == SESSION
    assert e["exit"] == 0 and not e["stopped"] and e["log"] == st["log"] and e["ended"] >= e["started"]
    on_disk = home / ".logs" / "jobs" / e["log"]
    assert on_disk.read_text(encoding="utf-8") == "".join(line + "\n" for line in d["log"])
    code, headers, body = c.get(f"/api/jobs/{e['log']}")
    assert code == 200 and headers["content-type"].startswith("text/plain") and body.decode() == on_disk.read_text()
    assert c.get_json(f"/api/jobs?project={PROJECT}")[1]["jobs"] == [e]
    assert c.get_json("/api/jobs?project=other")[1]["jobs"] == []


@pytest.mark.parametrize("name", ["nope.log", "..%2Fwroom.toml", "history.jsonl", "20261218-120000-room-1.txt"])
def test_unknown_job_logs_are_404(ui, name):
    _, c = ui
    assert c.get(f"/api/jobs/{name}")[0] == 404


def test_job_history_needs_the_login(ui):
    _, c = ui
    anon = Client(c.port, authed=False)
    assert anon.get("/api/jobs")[0] == 401


# --- export and git commits ----------------------------------------------------------------------

def test_export_endpoint(ui, project_dir):
    _, c = ui
    (project_dir / "bible" / "01-world.md").write_text("# World\n\n## Geography\nA <b>narrow</b> valley.\n")
    code, headers, body = c.get(f"{P}/export?format=html")
    assert code == 200 and headers["content-type"].startswith("text/html")
    assert headers["content-disposition"].startswith("inline;") and "default-src 'none'" in headers["content-security-policy"]
    assert b"A &lt;b&gt;narrow&lt;/b&gt; valley." in body and b"<script" not in body
    code, headers, body = c.get(f"{P}/export?format=epub&parts=bible")
    assert code == 200 and headers["content-type"] == "application/epub+zip" and body[30:58] == b"mimetypeapplication/epub+zip"
    assert headers["content-disposition"].startswith('attachment; filename="lantern-coast-')
    code, headers, body = c.get(f"{P}/export?format=md&parts=brief")
    assert code == 200 and body.startswith(b"---\ntitle:")
    assert c.get_json(f"{P}/export?format=pdf")[0] == 400
    assert c.get_json(f"{P}/export?format=md&parts=story")[0] == 409  # nothing written there yet
    assert c.get_json("/api/projects/nope/export")[0] == 404


def test_canon_changes_from_the_web_ui_are_committed(ui, home, monkeypatch):
    import subprocess
    _, c = ui
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for k in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{k}_NAME", "Test")
        monkeypatch.setenv(f"{k}_EMAIL", "t@example.invalid")
    git = lambda *a: subprocess.run(["git", *a], cwd=home, check=True, capture_output=True, text=True).stdout
    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "start")
    toml = home / "wroom.toml"
    toml.write_text(toml.read_text() + '\n[git]\ncommit = "decision"\n')
    code, r = c.post(f"{P}/decision", {"file": SESSION, "text": "The valley has exactly three states."})
    assert code == 200
    code, _ = c.post(f"{P}/revoke", {"id": r["id"]})
    assert code == 200
    assert git("log", "--format=%s").splitlines() == [f"{PROJECT}: {r['id']} revoked", f"{PROJECT}: {r['id']} locked",
                                                       "start"]
