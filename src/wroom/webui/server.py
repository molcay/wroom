"""Web UI for the writers' room: a Starlette app served by uvicorn.

    wr webui                        # http://<this-mac>:8787  (reachable on your local network)
    wr webui --port 9000
    wr webui --host 127.0.0.1       # this Mac only
    wr webui -p lantern-coast         # open that project first

One server serves every project in the home, under /api/projects/<slug>/…. Every browser sees
the same state: which job is running, the jobs waiting after it, its live output, the sessions.
One job (room / resume / audio / translation / bible update) runs at a time across the home;
the others wait in a queue. Jobs run as `wr …` subprocesses in their own process group, so Stop
can kill everything they started. Reads (sessions, decisions, the brief), locking a decision and
creating a project call the Python functions directly.

Everything that touches the shared job runs on the event loop, so it needs no locks.

Access needs the web UI account (HTTP Basic auth, see auth.py): `wr webui --set-password`, or
the form the server offers to this computer while there is none.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
import socket
import sys
import time
import tomllib
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote, urlparse

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from dataclasses import asdict

from wroom import brief as briefs
from wroom import questions, session
from wroom.config import AGENT_NAMES, CAN_EDIT, PROJECT_FILE, Config, ConfigError, list_projects
from wroom.decisions import (DecisionError, is_locked, lock_decision, parse_decisions, revoke_decision,
                                   supersede_decision)
from wroom.home import ProjectError, new_project, read_project
from wroom.joblog import JobLog
from wroom import export as exports
from wroom.gitcommit import commit as git_commit
from wroom.languages import KNOWN, SOURCE
from wroom.webui.auth import Account, AccountError, BasicAuth

STATIC = Path(__file__).parent / "static"
NAME_OK = re.compile(r"^[A-Za-z0-9._-]+$")
_TERMINAL_NOISE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\r")
MAX_BODY = 200_000
MAX_LINE = 1 << 20     # longest output line a job may print (asyncio's default is 64 KiB)
LOG_TAIL = 2000
PING_EVERY = 15.0      # seconds between SSE keep-alives

AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".aiff": "audio/aiff"}

DUPLICATE = "That job is already running or waiting."



def wr_command(*args: str) -> list[str]:
    """`wr …` with this interpreter, so the job runs the same code as the server."""
    return [sys.executable, "-m", "wroom.cli", *args]


def clean_line(raw: bytes) -> str:
    line = _TERMINAL_NOISE.sub("", raw.decode("utf-8", "replace")).rstrip("\n")
    return re.sub(r"^\^D", "", line)



# --- the shared job ----------------------------------------------------------------------------

def _public(entry: dict) -> dict:
    """A job as clients see it (without its command line)."""
    return {k: entry[k] for k in ("id", "kind", "label", "project", "file")}


class Job:
    """The one job that runs at a time across the home, the jobs waiting after it, and the
    running job's output. Shared by every client. Use it from the event loop only."""

    def __init__(self, home: Path):
        self.home = home
        self.version = 0          # bumps on every change; SSE clients wait for it to move
        self._changed = asyncio.Event()
        self.proc: asyncio.subprocess.Process | None = None
        self.state = {"id": 0, "running": False, "kind": None, "label": None, "project": None, "file": None,
                      "started": None, "ended": None, "exit": None, "stopped": False, "log": None}
        self.queue: list[dict] = []  # waiting jobs, oldest first: _public fields + "args"
        self._last_id = 0
        self._args: list[str] | None = None  # the running job's command line
        self.log: list[str] = []  # output lines of the current/last job
        self.joblog = JobLog(home)  # the same lines on disk, and the history of finished jobs
        self._logfile = None
        self._recorded = True     # the current/last job is in the history already
        self.files_version = 0    # bumps when a project's files change
        self.closing = False      # the server is shutting down: event streams should end
        self._tasks: set[asyncio.Task] = set()

    def public_state(self) -> dict:
        return dict(self.state, queue=[_public(e) for e in self.queue])

    def snapshot(self) -> tuple[dict, list[str], int]:
        return self.public_state(), self.log[-LOG_TAIL:], self.files_version

    def bump(self, files: bool = False) -> None:
        """Something changed: wake every SSE client."""
        if files:
            self.files_version += 1
        self.version += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait_change(self, seen_version: int, timeout: float) -> None:
        """Return once `version` differs from `seen_version`, or after `timeout` seconds."""
        if self.version != seen_version:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._changed.wait(), timeout)

    def close(self) -> None:
        """End every event stream, so shutdown doesn't wait for browsers to hang up."""
        self.closing = True
        self.bump()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)  # keep a reference: the loop holds tasks only weakly
        task.add_done_callback(self._tasks.discard)

    async def submit(self, kind: str, label: str, args: list[str], project: str,
                     file: str | None = None) -> dict | None:
        """Run a job now if none is running, else queue it. {"started": True}, or {"queued": n}
        (its place in the queue, from 1); None if the same job is already running or waiting."""
        if (self.state["running"] and self._args == args and self.state["project"] == project) or \
                any(e["args"] == args and e["project"] == project for e in self.queue):
            return None
        self._last_id += 1
        entry = {"id": self._last_id, "kind": kind, "label": label, "project": project, "file": file, "args": args}
        if self.state["running"] or self.queue:
            self.queue.append(entry)
            self.bump()
            return {"queued": len(self.queue), "id": entry["id"]}
        await self._run(entry)
        return {"started": True, "id": entry["id"]}

    def cancel(self, job_id: object) -> bool:
        """Take a waiting job out of the queue."""
        for e in self.queue:
            if e["id"] == job_id:
                self.queue.remove(e)
                self.bump()
                return True
        return False

    async def _run(self, entry: dict) -> None:
        """Start a job; if it can't start, go on with the next one in the queue."""
        while True:
            if await self._start(entry) or not self.queue or self.closing:
                return
            entry = self.queue.pop(0)

    def _out(self, line: str) -> None:
        """One line of the job's output: for the clients, and into its log file."""
        self.log.append(line)
        if self._logfile:
            try:
                self._logfile.write(line + "\n")
                self._logfile.flush()
            except OSError:
                self._logfile = None

    def _finish(self, code: int | None) -> None:
        """The job ended: note it in the state, close its log file and add it to the history."""
        self.state.update(running=False, ended=time.time(), exit=code)
        if self._recorded:
            return
        self._recorded = True
        if self._logfile:
            with contextlib.suppress(OSError):
                self._logfile.close()
            self._logfile = None
        self.joblog.finish({k: self.state[k] for k in ("kind", "label", "project", "file", "started", "ended",
                                                         "exit", "stopped", "log")})

    async def _start(self, entry: dict) -> bool:
        started = time.time()
        self.log = []
        self._args = entry["args"]
        log_name, self._logfile = self.joblog.open(entry["kind"], entry["id"], started)
        self._recorded = False
        self.state = {"id": entry["id"], "running": True, "kind": entry["kind"], "label": entry["label"],
                      "project": entry["project"], "file": entry["file"], "started": started,
                      "ended": None, "exit": None, "stopped": False, "log": log_name}
        env = dict(os.environ, TERM="dumb", PYTHONUNBUFFERED="1",
                   WR_HOME=str(self.home), WR_PROJECT=entry["project"])
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *entry["args"], cwd=self.home, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL, start_new_session=True, env=env, limit=MAX_LINE)
        except OSError as e:
            self.proc = None
            self._out(f"could not start the job: {e}")
            self._finish(-1)
            self.bump()
            return False
        self.bump()
        discussion = self.home / "projects" / entry["project"] / "discussion"
        self._spawn(self._pump(self.proc))
        self._spawn(self._watch_files(self.proc, started, discussion))
        return True

    async def _pump(self, proc: asyncio.subprocess.Process) -> None:
        try:
            while True:
                try:
                    raw = await proc.stdout.readline()
                except ValueError:  # a line longer than MAX_LINE: keep what fits and go on
                    raw = await proc.stdout.read(MAX_LINE)
                if not raw:
                    break
                self._out(clean_line(raw))
                self.bump()
            await proc.wait()
        finally:  # also when shutdown cancels us: the job still goes into the history
            self._finish(proc.returncode)
        self.bump(files=True)
        if self.queue and not self.closing:
            await self._run(self.queue.pop(0))

    @staticmethod
    def _files_signature(discussion: Path) -> tuple:
        sig = tuple(sorted((p.name, p.stat().st_mtime) for p in discussion.glob("*.md")))
        audio = discussion / "audio"
        if audio.exists():  # single files, and the clips in audio/<stem>/<lang>.<engine>/
            sig += tuple(sorted((p.relative_to(audio).as_posix(), p.stat().st_mtime) for p in audio.rglob("*")))
        return sig

    async def _watch_files(self, proc: asyncio.subprocess.Process, started: float, discussion: Path,
                           interval: float = 2.0) -> None:
        """While a job runs, notice which session file it writes and tell clients when files change."""
        last = None
        job_id = self.state["id"]
        while proc.returncode is None:
            await asyncio.sleep(interval)
            if self.state["id"] != job_id:
                return
            try:
                if not self.state["file"]:
                    newest = session.latest_session(discussion)
                    if newest and newest.stat().st_mtime >= started - 1:
                        self.state["file"] = newest.name
                        self.bump()
                sig = self._files_signature(discussion)
            except OSError:  # a file vanished between listing and stat
                continue
            if sig != last:
                last = sig
                self.bump(files=True)

    def stop(self) -> bool:
        """Stop the running job; the next one in the queue then starts."""
        p = self.proc
        if p and p.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(p.pid, signal.SIGTERM)  # start_new_session: its pid is the group id
            self.state["stopped"] = True
            self._out("■ Stopped from the web UI.")
            self.bump()
            return True
        return False

    async def shutdown(self, grace: float = 5.0) -> None:
        """Drop the queue, stop the job (SIGTERM, then SIGKILL after `grace` seconds) and finish its tasks."""
        self.closing = True
        self.queue.clear()
        p = self.proc
        if self.stop() and p is not None:
            try:
                await asyncio.wait_for(p.wait(), grace)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(p.pid, signal.SIGKILL)
                await p.wait()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


# --- reading a project -------------------------------------------------------------------------

def _synthesis_json(text: str | None) -> dict | None:
    body = session.last_synthesis(text) if text else ""
    if not body:
        return None
    syn = session.parse_synthesis(body)
    return {"blocks": syn.blocks, "proposals": syn.proposals, "questions": syn.questions}


class ProjectView:
    """One project, read for the routes, with its own settings."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.slug = cfg.project or ""

    def session_path(self, name: object) -> Path | None:
        """A session file named by a client, or None if the name is not a plain file in discussion/."""
        name = str(name or "")
        if not NAME_OK.match(name):
            return None
        p = self.cfg.discussion / name
        return p if p.is_file() else None

    def info(self) -> dict:
        """The project, its seats and its translation languages, for the header and the language switch."""
        name = self.slug
        try:
            name = tomllib.loads((self.cfg.project_dir / PROJECT_FILE).read_text(encoding="utf-8")).get("name") or name
        except (OSError, tomllib.TOMLDecodeError):
            pass
        return {"slug": self.slug, "name": name,
                "lead": {"agent": self.cfg.lead_agent, "name": self.cfg.lead_name, "role": self.cfg.lead_role},
                "critic": {"agent": self.cfg.critic_agent, "name": self.cfg.critic_name, "role": self.cfg.critic_role},
                "languages": [{"code": lang.code, "name": lang.name} for lang in self.cfg.translations],
                "type": self.cfg.project_type,
                "counts": {"decisions": sum(d.status == "active" for d in self.decisions()),
                           "questions": sum(q.status == "open" for q in self.questions())}}

    def _copies(self, p: Path) -> dict[str, Path]:
        """The session's translated copies, in the project's languages, that exist."""
        out = {}
        for code in self.cfg.languages:
            copy = session.translation_path(p, code)
            if copy.exists():
                out[code] = copy
        return out

    def session_files(self) -> list[dict]:
        if not self.cfg.discussion.is_dir():
            return []
        files = session.session_files(self.cfg.discussion)
        out = []
        for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True):
            text = p.read_text(encoding="utf-8", errors="replace")
            out.append({
                "file": p.name,
                "title": session.topic(text) or p.stem,
                "mtime": p.stat().st_mtime,
                "rounds": len(session.turns(text)) // 2,
                "translations": list(self._copies(p)),
                "has_synthesis": "\n## Synthesis" in text,
            })
        return out

    def decisions_text(self) -> str:
        p = self.cfg.decisions_file
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def decisions(self):
        return parse_decisions(self.decisions_text())

    def questions(self):
        return questions.read_questions(self.cfg)

    def brief(self) -> str:
        p = self.cfg.brief_file
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    def brief_json(self) -> dict:
        text = self.brief()
        return {"text": text, "form": briefs.form(text, self.cfg.type),
                "type": {"key": self.cfg.type.key, "name": self.cfg.type.name}}

    def save_brief_form(self, sections: list) -> None:
        """Write the form's values into BRIEF.md as it is now (see brief.apply)."""
        self.save_brief(briefs.apply(self.brief(), self.cfg.type, sections))

    def save_brief(self, text: str) -> None:
        p = self.cfg.brief_file
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        tmp.replace(p)  # agents reading it mid-session see the old or the new brief, never half

    def audio_url(self, a: Path) -> str:
        return f"/api/projects/{quote(self.slug)}/audio/" + quote(a.relative_to(self.cfg.audio).as_posix())

    def playlists(self, p: Path) -> list[dict]:
        """A session's clips: audio/<stem>/<lang>.<engine>/, in the order of its playlist.json,
        only the clips recorded so far."""
        from wroom.speech import PLAYLIST
        out = []
        root = self.cfg.audio / p.stem
        for folder in sorted(root.iterdir()) if root.is_dir() else []:
            lang, _, engine = folder.name.rpartition(".")
            if not folder.is_dir() or not lang:
                continue
            try:
                listed = json.loads((folder / PLAYLIST).read_text(encoding="utf-8"))["clips"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            files = {f.name.rsplit(".", 1)[0]: f for f in folder.iterdir() if f.suffix in AUDIO_TYPES}
            clips = [{"n": n, "title": c.get("title", ""), "kind": c.get("kind", ""),
                      "key": c["stem"].rpartition(".")[2], "url": self.audio_url(files[c["stem"]])}
                     for n, c in enumerate(listed, 1) if isinstance(c, dict) and c.get("stem") in files]
            out.append({"lang": lang, "engine": engine, "total": len(listed), "clips": clips})
        return out

    def audio_files(self, p: Path) -> list[dict]:
        """Single audio files made from a session: <stem>.<lang>[.summary][.sample].<engine>.<ext>
        (samples, and the whole-session files of wroom 0.1)."""
        audio = []
        if self.cfg.audio.exists():
            for a in sorted(f for f in self.cfg.audio.glob(p.stem + ".*") if f.is_file()):
                parts = a.name[len(p.stem) + 1:].split(".")  # e.g. tr.summary.edge.mp3
                audio.append({
                    "url": f"/api/projects/{quote(self.slug)}/audio/{quote(a.name)}",
                    "lang": parts[0],
                    "summary": "summary" in parts,
                    "sample": "sample" in parts,
                    "engine": parts[-2] if len(parts) >= 3 else "",
                    "name": a.name,
                })
        return audio

    def session_detail(self, p: Path) -> dict:
        en = p.read_text(encoding="utf-8", errors="replace")
        copies = {code: c.read_text(encoding="utf-8", errors="replace") for code, c in self._copies(p).items()}
        synthesis = {"en": _synthesis_json(en)} | {code: _synthesis_json(text) for code, text in copies.items()}
        if synthesis["en"]:
            dec = self.decisions_text()
            synthesis["en"]["locked"] = [is_locked(dec, pr) for pr in synthesis["en"]["proposals"]]
        return {"file": p.name, "en": en, "translations": copies, "synthesis": synthesis,
                "audio": self.audio_files(p), "playlists": self.playlists(p)}


class WebUI:
    """What the routes need: the home's settings, the account and the shared job.
    `cfg.project` is the project a browser opens first (wr webui -p), if any."""

    def __init__(self, cfg: Config, account: Account | None):
        self.cfg = cfg
        self.home = cfg.home
        self.account = account
        self.job = Job(cfg.home)

    def project(self, slug: str) -> ProjectView | None:
        """A project named by a client (ConfigError if its settings are broken), or None."""
        if slug not in list_projects(self.home):
            return None
        return ProjectView(Config.from_env(home=self.home, project=slug))

    def projects(self) -> list[dict]:
        out = []
        for slug in list_projects(self.home):
            try:
                p = read_project(self.home, slug)
                out.append({"slug": p.slug, "name": p.name, "created": p.created,
                            "sessions": p.sessions, "decisions": p.decisions})
            except ProjectError as e:
                out.append({"slug": slug, "name": slug, "error": str(e)})
        return out

    def create_project(self, b: dict) -> str:
        """A new project from the "New project" form; returns its slug (ProjectError if refused)."""
        langs = b.get("languages") or []
        if not isinstance(langs, list):
            raise ProjectError("languages must be a list of language codes")
        slug = b.get("slug") or None
        dest = new_project(self.home, str(b.get("name") or "")[:100], str(slug) if slug else None,
                           translations=[str(c) for c in langs][:20],
                           lead=str(b.get("lead") or "claude"), critic=str(b.get("critic") or "gemini"))
        self.job.bump(files=True)  # every browser's project list
        return dest.name

    def lock(self, view: ProjectView, text: str, p: Path) -> str:
        did = lock_decision(view.cfg, text, p.name)
        self.job.bump(files=True)
        return did


# --- routes ------------------------------------------------------------------------------------

def _json(obj: object, code: int = 200) -> JSONResponse:
    return JSONResponse(obj, status_code=code, headers={"Cache-Control": "no-store"})


def _rounds(body: dict) -> str:
    try:
        return str(max(1, min(10, int(body.get("rounds", 2)))))
    except (TypeError, ValueError):
        return "2"


def _same_origin(req: Request) -> bool:
    """Browsers send Basic credentials with cross-site requests too: refuse a POST whose Origin
    is another site. (No Origin header: not a cross-site browser request.)"""
    origin = req.headers.get("origin")
    return origin is None or urlparse(origin).netloc == req.headers.get("host")


async def _read_json(req: Request) -> dict | None:
    """The POST body as a JSON object, or None if it is too big or not a JSON object."""
    try:
        if int(req.headers.get("content-length") or 0) > MAX_BODY:
            return None
    except ValueError:
        return None
    raw = await req.body()
    if len(raw) > MAX_BODY:
        return None
    try:
        b = json.loads(raw or b"{}")
    except ValueError:
        return None
    return b if isinstance(b, dict) else None


async def _post_body(req: Request) -> dict | Response:
    """The JSON body of a POST, or the response refusing it."""
    if not _same_origin(req):
        return _json({"error": "cross-site request refused"}, 403)
    if not req.headers.get("content-type", "").startswith("application/json"):
        return _json({"error": "JSON only"}, 415)
    b = await _read_json(req)
    if b is None:
        return _json({"error": "bad request"}, 400)
    return b


def build_app(ui: WebUI) -> Starlette:
    job = ui.job

    def project_or_error(req: Request) -> ProjectView | Response:
        try:
            view = ui.project(req.path_params["slug"])
        except ConfigError as e:
            return _json({"error": str(e)}, 500)
        return view if view else _json({"error": "no such project"}, 404)

    async def index(req: Request) -> Response:
        return FileResponse(STATIC / "index.html", media_type="text/html; charset=utf-8")

    async def state(req: Request) -> Response:
        st, log, fv = job.snapshot()
        return _json({"job": st, "log": log, "files_version": fv})

    async def projects(req: Request) -> Response:
        if req.method == "POST":
            b = await _post_body(req)
            if isinstance(b, Response):
                return b
            try:
                return _json({"slug": ui.create_project(b)})
            except (ProjectError, ConfigError) as e:
                return _json({"error": str(e)}, 400)
        return _json({
            "projects": ui.projects(),
            "default": ui.cfg.project,
            "languages": [{"code": c, "name": lang.name} for c, lang in KNOWN.items() if c != SOURCE],
            "agents": [{"agent": k, "name": n, "can_lead": k in CAN_EDIT} for k, n in AGENT_NAMES.items()],
        })

    async def sessions(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        return _json({"sessions": view.session_files(), "project": view.info()})

    async def session_detail(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        p = view.session_path(req.query_params.get("file", ""))
        if not p:
            return _json({"error": "no such session"}, 404)
        return _json(view.session_detail(p))

    async def decisions(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        return _json({"text": view.decisions_text(), "decisions": [asdict(d) for d in view.decisions()]})

    async def project_dashboard(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        from wroom.dashboard import dashboard
        return _json(dashboard(view.cfg))

    async def open_questions(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        return _json({"questions": [asdict(q) for q in view.questions()]})

    async def committed(view: ProjectView, message: str) -> None:
        """The optional git commit after a change to canon ([git] commit = "decision"), off the event loop."""
        note = await asyncio.to_thread(git_commit, view.cfg, "decision", message)
        if note:
            print(note, file=sys.stderr)

    async def export(req: Request) -> Response:
        """The project as one document: ?format=md|html|epub&parts=bible,story,…  HTML opens in the
        browser (to print as PDF); the others download."""
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        fmt = req.query_params.get("format", "html")
        if fmt not in ("md", "html", "epub"):
            return _json({"error": "format must be md, html or epub (PDF: print the HTML)"}, 400)
        parts = tuple(p for p in req.query_params.get("parts", ",".join(exports.DEFAULT_PARTS)).split(",") if p)
        try:
            book = await asyncio.to_thread(exports.gather, view.cfg, parts,
                                           req.query_params.get("empty") == "1")
            data = await asyncio.to_thread(exports.render, book, fmt)
        except exports.ExportError as e:
            return _json({"error": str(e)}, 409)
        name = f"{view.slug}-{book.date}.{fmt}"
        types = {"md": "text/markdown; charset=utf-8", "html": "text/html; charset=utf-8",
                 "epub": "application/epub+zip"}
        how = "inline" if fmt == "html" else "attachment"
        return Response(data, media_type=types[fmt], headers={
            "Content-Disposition": f'{how}; filename="{name}"', "Cache-Control": "no-store",
            # the page is the room's own text, escaped: it needs no scripts and may load nothing
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})

    async def brief(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        if req.method == "POST":
            b = await _post_body(req)
            if isinstance(b, Response):
                return b
            text, form = b.get("text"), b.get("form")
            if isinstance(text, str):  # advanced mode: the file as typed
                view.save_brief(text)
            elif isinstance(form, dict) and isinstance(form.get("sections"), list):
                view.save_brief_form(form["sections"])
            else:
                return _json({"error": "send text, or form: {sections: […]}"}, 400)
            job.bump(files=True)
            await committed(view, "brief saved")
            return _json({"saved": True, **view.brief_json()})
        return _json(view.brief_json())

    async def audio(req: Request) -> Response:
        view = project_or_error(req)
        if isinstance(view, Response):
            return PlainTextResponse("not found", status_code=404)
        parts = req.path_params["name"].split("/")
        root = view.cfg.audio.resolve()
        p = view.cfg.audio.joinpath(*parts)
        if (len(parts) in (1, 3) and all(NAME_OK.match(x) and x.strip(".") for x in parts)
                and p.suffix in AUDIO_TYPES and p.is_file() and p.resolve().is_relative_to(root)):
            return FileResponse(p, media_type=AUDIO_TYPES[p.suffix])
        return PlainTextResponse("not found", status_code=404)

    async def events(req: Request) -> Response:
        """Server-sent events: `state` on every change, `log` lines (from the job's start for a
        new client or a new job), `files` when sessions, audio or projects changed, `ping` when idle.
        Starlette cancels the generator when the client goes away."""

        async def stream() -> AsyncIterator[str]:
            sent_lines, sent_ver, sent_fv, sent_id, first = 0, -1, -1, None, True
            while True:
                if not first:
                    await job.wait_change(sent_ver, PING_EVERY)
                if job.closing:
                    return
                ver, st, fv = job.version, job.public_state(), job.files_version
                if first or st["id"] != sent_id:  # a new client or a new job: its log from the start
                    sent_lines, sent_id = 0, st["id"]
                new = job.log[sent_lines:]
                msgs = []
                if ver != sent_ver or first:
                    msgs.append(("state", st))
                if new:
                    msgs.append(("log", {"from": sent_lines, "lines": new}))
                if fv != sent_fv and not first:
                    msgs.append(("files", {"v": fv}))
                if not msgs:
                    msgs.append(("ping", {}))
                yield "".join(f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n" for ev, data in msgs)
                sent_lines += len(new)
                sent_ver, sent_fv, first = ver, fv, False

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def jobs(req: Request) -> Response:
        """Finished jobs, newest first (?project=<slug> for one project's)."""
        try:
            limit = max(1, min(int(req.query_params.get("limit", 50)), 500))
        except ValueError:
            limit = 50
        return _json({"jobs": job.joblog.history(req.query_params.get("project") or None, limit)})

    async def job_log(req: Request) -> Response:
        p = job.joblog.path(req.path_params["name"])
        if not p:
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(p, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"})

    async def stop(req: Request) -> Response:
        b = await _post_body(req)
        if isinstance(b, Response):
            return b
        return _json({"stopped": job.stop()})

    async def cancel(req: Request) -> Response:
        b = await _post_body(req)
        if isinstance(b, Response):
            return b
        return _json({"cancelled": job.cancel(b.get("id"))})

    async def action(req: Request) -> Response:
        b = await _post_body(req)
        if isinstance(b, Response):
            return b
        view = project_or_error(req)
        if isinstance(view, Response):
            return view
        slug, action = view.slug, req.path_params["action"]

        if action in ("revoke", "supersede", "answer", "dismiss"):  # quick edits, not jobs
            try:
                if action == "revoke":
                    result = {"id": revoke_decision(view.cfg, str(b.get("id", "")))}
                    message = f"{result['id']} revoked"
                elif action == "supersede":
                    old = str(b.get("id", "")).strip().upper()
                    result = {"id": supersede_decision(view.cfg, old, str(b.get("text", "")))}
                    message = f"{result['id']} supersedes {old}"
                else:
                    qid = b.get("id")
                    if not isinstance(qid, int) or isinstance(qid, bool):
                        return _json({"error": "id must be a question number"}, 400)
                    if action == "answer":
                        questions.answer_question(view.cfg, qid, str(b.get("answer", "")))
                    else:
                        questions.dismiss_question(view.cfg, qid)
                    result = {"id": qid}
                    message = f"question {qid} {'answered' if action == 'answer' else 'dismissed'}"
            except (DecisionError, questions.QuestionError) as e:
                return _json({"error": str(e)}, 409)
            job.bump(files=True)
            await committed(view, message)
            return _json(result)

        if action == "run":
            topic = " ".join(str(b.get("topic", "")).split())[:300]
            if not topic:
                return _json({"error": "topic is required"}, 400)
            flags = ["--critic-first"] if b.get("critic_first") else []
            spec = ("session", f"New session: {topic}", wr_command("session", *flags, "--", topic, _rounds(b)), None)
        elif action == "update-bible":
            focus = str(b.get("focus", "")).strip()[:500]
            spec = ("bible", "Update bible", wr_command("bible", *(["--", focus] if focus else [])), None)
        elif action in ("resume", "listen", "translate", "decision"):
            p = view.session_path(b.get("file"))
            if not p:
                return _json({"error": "no such session"}, 404)
            name = p.name
            if action == "decision":
                try:
                    did = ui.lock(view, str(b.get("text", "")), p)
                except DecisionError as e:
                    return _json({"error": str(e)}, 409)
                await committed(view, f"{did} locked")
                return _json({"id": did})
            if action == "resume":
                answers = b.get("answers") or []
                if not isinstance(answers, list) or not all(isinstance(a, dict) for a in answers):
                    return _json({"error": "answers must be a list of {question, answer}"}, 400)
                pairs = [(str(a.get("question", "")), str(a.get("answer", ""))) for a in answers][:50]
                note = questions.answers_note(pairs, str(b.get("note", ""))).strip()[:20000]
                if pairs:  # the answers are kept in OPEN_QUESTIONS.md too
                    questions.record_answers(view.cfg, f"discussion/{name}", pairs)
                    job.bump(files=True)
                args = wr_command("resume", "--", name, _rounds(b), *([note] if note else []))
                spec = ("resume", f"Continue: {name}", args, name)
            elif action == "listen":
                langs = ("en", *view.cfg.languages)
                lang = b.get("lang") if b.get("lang") in langs else "all"
                engine = b.get("engine") if b.get("engine") in ("auto", "edge", "piper", "all") else "auto"
                args = wr_command("listen", "--lang", lang, "--engine", engine,
                                  *(["--summary"] if b.get("summary") else []), "--", name)
                spec = ("audio", f"Audio: {name}", args, name)
            else:
                lang = b.get("lang")
                only = ["--lang", lang] if lang in view.cfg.languages else []
                spec = ("translate", f"Translate: {name}", wr_command("translate", *only, "--", name), name)
        else:
            return _json({"error": "not found"}, 404)

        kind, label, args, file = spec
        result = await job.submit(kind, label, args, slug, file)
        return _json(result) if result else _json({"error": DUPLICATE}, 409)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        yield
        await job.shutdown()  # the server is going away: don't leave a job running unattended

    project = "/api/projects/{slug}"
    routes = [
        Route("/", index),
        Mount("/ui", StaticFiles(directory=STATIC)),
        Route("/api/state", state),
        Route("/api/events", events),
        Route("/api/stop", stop, methods=["POST"]),
        Route("/api/cancel", cancel, methods=["POST"]),
        Route("/api/jobs", jobs),
        Route("/api/jobs/{name}", job_log),
        Route("/api/projects", projects, methods=["GET", "POST"]),
        Route(project + "/sessions", sessions),
        Route(project + "/session", session_detail),
        Route(project + "/decisions", decisions),
        Route(project + "/questions", open_questions),
        Route(project + "/dashboard", project_dashboard),
        Route(project + "/brief", brief, methods=["GET", "POST"]),
        Route(project + "/export", export),
        Route(project + "/audio/{name:path}", audio),
        Route(project + "/{action}", action, methods=["POST"]),
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(BasicAuth, account=ui.account, save_to=ui.cfg.webui_auth_file)
    return app


# --- serving -----------------------------------------------------------------------------------

def bind(host: str, port: int) -> socket.socket:
    """A listening socket (port 0 picks a free one), so the real port is known before serving."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    return socket.create_server((host, port), family=family)


class Server(uvicorn.Server):
    """uvicorn, plus: on Ctrl+C, end the event streams first (they never end on their own)."""

    def __init__(self, config: uvicorn.Config, ui: WebUI):
        super().__init__(config)
        self.ui = ui
        self._loop: asyncio.AbstractEventLoop | None = None

    async def serve(self, sockets: list[socket.socket] | None = None) -> None:
        self._loop = asyncio.get_running_loop()
        await super().serve(sockets)

    def handle_exit(self, sig: int, frame) -> None:
        super().handle_exit(sig, frame)
        if self._loop and not self._loop.is_closed():  # a signal handler: hand over to the loop
            self._loop.call_soon_threadsafe(self.ui.job.close)


NO_ACCOUNT = object()  # make_server(account=NO_ACCOUNT): start in setup mode whatever .webui-auth holds


def make_server(cfg: Config, host: str | None = None, port: int | None = None,
                account: Account | object | None = None) -> tuple[Server, socket.socket, WebUI]:
    """A uvicorn server for the app, its bound socket, and the app state behind it.
    The account defaults to the one in .webui-auth; with none there, the server starts in setup
    mode (see auth.py). A damaged .webui-auth raises AccountError.
    Run it with `server.run(sockets=[sock])`; set `server.should_exit = True` to stop."""
    if account is NO_ACCOUNT:
        account = None
    elif account is None and cfg.webui_auth_file.exists():
        account = Account.load(cfg.webui_auth_file)
    ui = WebUI(cfg, account)
    sock = bind(cfg.webui_host if host is None else host, cfg.webui_port if port is None else port)
    config = uvicorn.Config(build_app(ui), log_level="warning", access_log=False,
                            timeout_graceful_shutdown=2)  # open SSE streams would otherwise hold Ctrl+C
    return Server(config, ui), sock, ui


def lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packet is sent; this just picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


def serve(cfg: Config, host: str | None = None, port: int | None = None) -> int:
    try:
        server, sock, ui = make_server(cfg, host, port)
    except AccountError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: can't listen on {host or cfg.webui_host}:{port or cfg.webui_port}: {e}", file=sys.stderr)
        return 1
    host, port = sock.getsockname()[:2]
    count = len(list_projects(cfg.home))
    print(f"Writers' room web UI is running for {cfg.home} ({count} project{'' if count == 1 else 's'}).\n")
    print(f"  This Mac:      http://localhost:{port}/")
    ip = lan_ip()
    if host in ("0.0.0.0", "::", "") and ip:
        print(f"  Other devices: http://{ip}:{port}/")
        hn = socket.gethostname()
        if hn.endswith(".local") or "." not in hn:
            print(f"            or: http://{hn if hn.endswith('.local') else hn + '.local'}:{port}/")
    if ui.account:
        print(f"\nLog in as {ui.account.user!r} (change it with: wr webui --set-password).")
    elif host in ("0.0.0.0", "::", "", "127.0.0.1", "::1"):
        print(f"\nNo account yet: open http://localhost:{port}/ on this Mac to create it "
              "(or run: wr webui --set-password).")
    else:
        print("\nNo account yet, and this address can't be reached as localhost: stop the server and run "
              "wr webui --set-password first.")
    print("Stop the server with Ctrl+C.\n", flush=True)
    try:
        server.run(sockets=[sock])  # uvicorn handles Ctrl+C; the lifespan stops a running job
    finally:
        sock.close()
    print("Stopped.")
    return 0
