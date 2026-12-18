"""Optional git commits: `[git] commit` in wroom.toml or project.toml (or WR_GIT_COMMIT).

    off        never (the default)
    session    after each session, resumed session, bible update or review, and translation
    decision   those, and after every change to canon: a locked, revoked or superseded decision,
               an answered or dismissed question, a saved brief

The commit holds the project's folder only (`git add -A -- projects/<slug>`, then
`git commit -- projects/<slug>`), in the git repository the home is in, so anything else you had
staged stays staged and uncommitted. wr never pushes. Nothing to commit: nothing happens. A
failure (no repository, no git, no user.name) is reported and never fails the command.
"""

from __future__ import annotations

import shutil
import subprocess

from wroom.config import Config

TIMEOUT = 60.0
LEVELS = {"off": 0, "session": 1, "decision": 2}


def wanted(cfg: Config, event: str) -> bool:
    return LEVELS.get(cfg.git_commit, 0) >= LEVELS[event]


def _git(git: str, cwd, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([git, *args], cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT,
                          stdin=subprocess.DEVNULL)


def commit(cfg: Config, event: str, message: str) -> str | None:
    """Commit the project's changes if the setting asks for it after `event` (session or decision).
    Returns a line to show (committed, or why not), or None when there was nothing to do."""
    if not wanted(cfg, event):
        return None
    git = shutil.which("git")
    if not git:
        return "git commit skipped: git is not installed"
    try:
        top = _git(git, cfg.home, "rev-parse", "--show-toplevel")
        if top.returncode != 0:
            return f"git commit skipped: {cfg.home} is not in a git repository (run: git init there)"
        rel = cfg.project_dir.resolve().relative_to(_resolve(top.stdout.strip())).as_posix()
        add = _git(git, cfg.home, "add", "-A", "--", f":(top){rel}")
        if add.returncode != 0:
            return f"git commit failed: {_why(add)}"
        if _git(git, cfg.home, "diff", "--cached", "--quiet", "--", f":(top){rel}").returncode == 0:
            return None
        subject = f"{cfg.project}: {' '.join(message.split())}"
        if len(subject) > 72:
            subject = subject[:71] + "…"
        done = _git(git, cfg.home, "commit", "-q", "-m", subject, "-m", "Committed by wr ([git] commit setting).",
                    "--", f":(top){rel}")
        if done.returncode != 0:
            return f"git commit failed: {_why(done)}"
        return f"git: committed “{subject}”"
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        return f"git commit failed: {e}"


def _resolve(path: str):
    from pathlib import Path
    return Path(path).resolve()


def _why(r: subprocess.CompletedProcess) -> str:
    lines = (r.stderr or r.stdout).strip().splitlines()
    return lines[-1] if lines else f"exit {r.returncode}"
