"""`wr doctor`: is everything the room needs in place?

Checks, without spending anything: this home and each project's settings, the agent CLIs
(found, and their --version), the speech engines and the Piper voices each project needs, the
web UI's login and the job logs. `--live` also sends each agent the projects use one short
prompt, from a project's folder like a real turn, which shows that it is signed in.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from wroom import __version__
from wroom.config import AGENT_NAMES, HOME_FILE, Config, ConfigError, find_home, list_projects

OK, INFO, WARN, FAIL = "ok", "info", "warn", "fail"
MARK = {OK: "✓", INFO: "·", WARN: "!", FAIL: "✗"}
VERSION_TIMEOUT = 15.0
LIVE_TIMEOUT = 180.0
LIVE_PROMPT = "This is a connection check from `wr doctor`. Reply with the single word: OK"

BINARIES = {"claude": ("CLAUDE_BIN", "claude", "Install Claude Code: https://claude.com/claude-code"),
            "gemini": ("AGY_BIN", "agy", "Install the Antigravity CLI (agy) and sign in"),
            "codex": ("CODEX_BIN", "codex", "Install the Codex CLI: npm install -g @openai/codex")}


@dataclass
class Check:
    status: str
    what: str
    detail: str = ""


@dataclass
class Report:
    sections: list[tuple[str, list[Check]]] = field(default_factory=list)

    def add(self, title: str) -> list[Check]:
        checks: list[Check] = []
        self.sections.append((title, checks))
        return checks

    @property
    def failed(self) -> bool:
        return any(c.status == FAIL for _, checks in self.sections for c in checks)

    def text(self) -> str:
        out = []
        for title, checks in self.sections:
            out.append(title)
            for c in checks:
                out.append(f"  {MARK[c.status]} {c.what}" + (f": {c.detail}" if c.detail else ""))
            out.append("")
        problems = sum(c.status == FAIL for _, cs in self.sections for c in cs)
        warnings = sum(c.status == WARN for _, cs in self.sections for c in cs)
        out.append(f"{problems} problem(s), {warnings} warning(s)." if problems or warnings else "All good.")
        return "\n".join(out)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def binary_version(path: str) -> tuple[bool, str]:
    """`<cli> --version`: (worked, its first line or the error)."""
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=VERSION_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, f"--version gave no answer in {VERSION_TIMEOUT:.0f} s"
    except OSError as e:
        return False, str(e)
    line = _first_line(r.stdout) or _first_line(r.stderr)
    return r.returncode == 0, line or f"--version exited with {r.returncode}"


def _check_format(checks: list[Check], what: str, path: Path) -> None:
    from wroom.home import FORMAT
    from wroom.upgrade import read_format
    found = read_format(path)
    if found is None:
        checks.append(Check(WARN, what, f"no format number in {path.name}"))
    elif found > FORMAT:
        checks.append(Check(FAIL, what, f"format {found} is newer than this wr understands ({FORMAT}): update wroom"))
    elif found < FORMAT:
        checks.append(Check(WARN, what, f"format {found}, older than {FORMAT}: run wr upgrade"))


def doctor(env: dict[str, str] | None = None, cwd: Path | None = None, live: bool = False) -> Report:
    env = dict(os.environ if env is None else env)
    report = Report()

    tool = report.add("wroom")
    tool.append(Check(OK, f"wr {__version__}", f"Python {platform.python_version()} ({sys.executable})"))

    # --- the home and its projects ----------------------------------------------------------
    place = report.add("Writers' room")
    home: Path | None = None
    configs: dict[str, Config] = {}
    try:
        home = find_home(env, cwd)
    except ConfigError as e:
        place.append(Check(FAIL, "no writers' room here", str(e)))
    if home:
        place.append(Check(OK, str(home)))
        _check_format(place, HOME_FILE, home / HOME_FILE)
        slugs = list_projects(home)
        if not slugs:
            place.append(Check(INFO, "no projects yet", 'start one with: wr new "My story"'))
        for slug in slugs:
            try:
                cfg = Config.from_env(env, home=home, project=slug)
            except ConfigError as e:
                place.append(Check(FAIL, f"projects/{slug}", str(e)))
                continue
            configs[slug] = cfg
            langs = ", ".join(lang.name for lang in cfg.translations) or "English only"
            place.append(Check(OK, f"projects/{slug}",
                               f"{cfg.type.name} · lead {cfg.lead_name}, critic {cfg.critic_name} · {langs}"))
            _check_format(place, f"projects/{slug}/project.toml", cfg.project_dir / "project.toml")

    # --- agents --------------------------------------------------------------------------------
    agents = report.add("Agents")
    used: dict[str, list[str]] = {key: [] for key in AGENT_NAMES}
    for slug, cfg in configs.items():
        used[cfg.lead_agent].append(slug)
        used[cfg.critic_agent].append(slug)
        if cfg.languages and cfg.auto_translate:
            used[cfg.translator].append(slug)
    working: dict[str, str] = {}
    for key, name in AGENT_NAMES.items():
        var, default, hint = BINARIES[key]
        binary = env.get(var) or default
        users = sorted(set(used[key]))
        needed = f"used by {', '.join(users)}" if users else "no project uses it"
        path = shutil.which(binary, path=env.get("PATH"))
        if not path:
            status = FAIL if users else INFO
            agents.append(Check(status, f"{name} ({binary})", f"not found; {needed}. {hint}, or set {var}."))
            continue
        ok, line = binary_version(path)
        agents.append(Check(OK if ok else (FAIL if users else WARN), f"{name} ({binary})", f"{line} · {needed}"))
        if ok:
            working[key] = path
    bridge = env.get("AGY_BRIDGE_BIN") or "agy-bridge"
    if shutil.which(bridge, path=env.get("PATH")):
        agents.append(Check(INFO, f"agy bridge ({bridge})", "found: Gemini falls back to it"))

    if live:
        for key in working:
            users = sorted(set(used[key]))
            if not users:
                continue
            agents.append(live_check(configs[users[0]], key))
    elif configs:
        agents.append(Check(INFO, "sign-ins not checked",
                            "wr doctor --live sends each agent one short prompt (uses a little of your quota)"))

    # --- speech --------------------------------------------------------------------------------
    report.sections.append(("Speech", speech_checks(configs)))

    # --- export and git ------------------------------------------------------------------------
    other = report.add("Export and git")
    pandoc = env.get("PANDOC_BIN") or "pandoc"
    if shutil.which(pandoc, path=env.get("PATH")):
        other.append(Check(OK, f"pandoc ({pandoc})", "wr export --format pdf works (with a PDF engine)"))
    else:
        other.append(Check(INFO, "pandoc not found", "PDF: export HTML and print it to PDF from the browser"))
    commits = {slug: cfg.git_commit for slug, cfg in configs.items() if cfg.git_commit != "off"}
    if commits and home:
        git = shutil.which("git", path=env.get("PATH"))
        inside = bool(git) and subprocess.run([git, "rev-parse", "--git-dir"], cwd=home, capture_output=True,
                                              stdin=subprocess.DEVNULL).returncode == 0
        detail = ", ".join(f"{slug} ({mode})" for slug, mode in commits.items())
        if inside:
            other.append(Check(OK, "git commits on", detail))
        else:
            other.append(Check(WARN, "git commits on, but no repository",
                               f"{detail}: run git init in {home}" if git else f"{detail}: git is not installed"))

    # --- web UI and logs ---------------------------------------------------------------------
    web = report.add("Web UI")
    if home:
        from wroom.joblog import JobLog
        from wroom.webui.auth import Account, AccountError
        auth = home / ".webui-auth"
        if not auth.exists():
            web.append(Check(WARN, "no login yet",
                             "wr webui --set-password (or open the web UI on this computer to create one)"))
        else:
            try:
                Account.load(auth)
                web.append(Check(OK, "login set", ".webui-auth"))
            except AccountError as e:
                web.append(Check(FAIL, ".webui-auth is damaged", f"{e}; set it again: wr webui --set-password"))
        logs = JobLog(home)
        count = len(list(logs.dir.glob("*.log"))) if logs.dir.is_dir() else 0
        web.append(Check(INFO, "job logs", f"{count} in {logs.dir}" if count else "none yet"))
    return report


def live_check(cfg: Config, agent: str) -> Check:
    """One short prompt through the same code path as a real turn."""
    from dataclasses import replace

    from wroom.agents import AgentError, ask

    name = AGENT_NAMES[agent]
    try:
        reply = ask(replace(cfg, agent_timeout=min(cfg.agent_timeout, LIVE_TIMEOUT)), agent, LIVE_PROMPT)
    except AgentError as e:
        return Check(FAIL, f"{name} answers", f"{_first_line(str(e))} (signed in?)")
    return Check(OK, f"{name} answers", f"from projects/{cfg.project}: {_first_line(reply)[:60]!r}")


def speech_checks(configs: dict[str, Config]) -> list[Check]:
    from wroom import speech
    from wroom.languages import SOURCE

    checks: list[Check] = []
    try:
        import edge_tts  # noqa: F401
        checks.append(Check(OK, "edge-tts installed", "needs internet when it speaks"))
    except ImportError:
        checks.append(Check(WARN, "edge-tts missing", "reinstall wroom"))
    try:
        import piper_tts  # noqa: F401
        piper = True
        checks.append(Check(OK, "Piper installed", "speaks offline, with downloaded voices"))
    except ImportError:
        piper = False
        checks.append(Check(WARN, "Piper missing", "reinstall wroom"))

    if piper:
        missing: dict[str, list[str]] = {}
        have = 0
        for slug, cfg in configs.items():
            for code in (SOURCE, *cfg.languages):
                try:
                    voice = cfg.voice("piper", code)
                except ConfigError:
                    continue
                if speech.piper_model(cfg, voice).exists():
                    have += 1
                else:
                    missing.setdefault(voice, []).append(slug)
        for voice, slugs in missing.items():
            slugs = sorted(set(slugs))
            checks.append(Check(WARN, f"Piper voice {voice} not downloaded",
                                f"needed by {', '.join(slugs)}: wr setup-tts -p {slugs[0]}"))
        if configs and not missing:
            checks.append(Check(OK, "Piper voices", "every project's voices are downloaded"))

    if sys.platform == "darwin":
        if not shutil.which("afconvert"):
            checks.append(Check(INFO, "afconvert not found", "Piper audio stays .wav"))
        if not shutil.which("afplay"):
            checks.append(Check(INFO, "afplay not found", "--play can't play audio"))
    return checks
