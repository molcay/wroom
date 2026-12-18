"""Job logs on disk and the job history, at the home's root (not committed):

    .logs/jobs/<YYYYmmdd-HHMMSS>-<kind>-<n>.log    one job's output, written as it runs
    .logs/history.jsonl                            one line per finished job, oldest first

The web UI's jobs write here, so a job's output survives a reload, a restart or a crash, and
`wr jobs` / the web UI's History list what ran, when, and how it ended. Only the newest KEEP
logs are kept; history lines whose log is gone are dropped with it.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from pathlib import Path
from typing import TextIO

LOGS = ".logs"
KEEP = 200
LOG_NAME = re.compile(r"^\d{8}-\d{6}-[a-z-]+-\d+\.log$")


class JobLog:
    def __init__(self, home: Path, keep: int = KEEP):
        self.root = home / LOGS
        self.dir = self.root / "jobs"
        self.history_file = self.root / "history.jsonl"
        self.keep = keep

    # --- writing ---------------------------------------------------------------------------
    def open(self, kind: str, job_id: int, started: float) -> tuple[str, TextIO | None]:
        """A new log file for a job: its name, and the file to write lines to (None if the
        folder can't be written: the job still runs, without a log on disk)."""
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
        safe_kind = re.sub(r"[^a-z-]", "", kind.lower()) or "job"
        name = f"{stamp}-{safe_kind}-{job_id}.log"
        n = 1
        while (self.dir / name).exists():  # same second, same id (a restarted server)
            n += 1
            name = f"{stamp}-{safe_kind}-{job_id}{n}.log"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            return name, open(self.dir / name, "w", encoding="utf-8")
        except OSError:
            return name, None

    def finish(self, entry: dict) -> None:
        """Record a finished job (kind, label, project, file, started, ended, exit, log) and
        drop the oldest logs beyond `keep`."""
        with contextlib.suppress(OSError):
            self.root.mkdir(parents=True, exist_ok=True)
            with open(self.history_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._prune()

    def _prune(self) -> None:
        logs = sorted(p for p in self.dir.glob("*.log") if LOG_NAME.match(p.name))
        if len(logs) <= self.keep:
            return
        for p in logs[:-self.keep]:
            p.unlink(missing_ok=True)
        kept = {p.name for p in logs[-self.keep:]}
        lines = [e for e in self._entries() if e.get("log") in kept]
        tmp = self.history_file.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in lines), encoding="utf-8")
        tmp.replace(self.history_file)

    # --- reading ---------------------------------------------------------------------------
    def _entries(self) -> list[dict]:
        try:
            raw = self.history_file.read_text(encoding="utf-8")
        except OSError:
            return []
        out = []
        for line in raw.splitlines():
            with contextlib.suppress(ValueError):
                e = json.loads(line)
                if isinstance(e, dict):
                    out.append(e)
        return out

    def history(self, project: str | None = None, limit: int = 50) -> list[dict]:
        """Finished jobs, newest first; only one project's if `project` is given."""
        found = [e for e in reversed(self._entries()) if project is None or e.get("project") == project]
        return found[:limit]

    def path(self, name: str) -> Path | None:
        """A log file by name, or None (also for names that aren't log names)."""
        if not LOG_NAME.match(name):
            return None
        p = self.dir / name
        return p if p.is_file() else None


def outcome(entry: dict) -> str:
    """How a job ended, in a word: done, failed (exit n), stopped."""
    code = entry.get("exit")
    if code == 0:
        return "done"
    if entry.get("stopped"):
        return "stopped"
    return f"failed (exit {code})"
