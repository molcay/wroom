"""Locking, revoking and superseding decisions in DECISIONS.md.

    - **D-007** · 2026-12-17 · <decision text> · (discussion/<session file>)

A decision is never deleted or renumbered. Revoking or superseding one strikes its text through
and marks the line; a superseding decision is a new line that names the one it replaces:

    - **D-004** · 2026-12-16 · ~~<old text>~~ · (discussion/…) · REVOKED 2026-12-20
    - **D-004** · 2026-12-16 · ~~<old text>~~ · (discussion/…) · SUPERSEDED by D-009 2026-12-20
    - **D-009** · 2026-12-20 · <new text> · (supersedes D-004)

The next id is the highest id on a line starting `- **D-` plus one, so the commented-out
example in DECISIONS.md never counts. The CLI and the web UI share these functions.
"""

from __future__ import annotations

import fcntl
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from wroom import session
from wroom.config import Config

_ID_RE = re.compile(r"^- \*\*D-(\d+)", re.M)
_LINE_RE = re.compile(r"^- \*\*(D-\d+)\*\* · (.*)$")
_STATUS_RE = re.compile(r"^(REVOKED|SUPERSEDED by (D-\d+))\b")
_DID_RE = re.compile(r"^D-\d+$")

# Told to the agents wherever they read DECISIONS.md, so existing projects follow it too.
CANON_NOTE = ("In DECISIONS.md, entries that are struck through and marked REVOKED or SUPERSEDED "
              "are no longer canon: ignore them.")


class DecisionError(Exception):
    pass


def normalize(text: str) -> str:
    return " ".join(text.split())


def next_id(decisions_text: str) -> str:
    ids = [int(x) for x in _ID_RE.findall(decisions_text)]
    return "D-%03d" % ((max(ids) if ids else 0) + 1)


def is_locked(decisions_text: str, text: str) -> bool:
    """The text is a decision in force (a revoked or superseded one is struck through: not this)."""
    return f"· {normalize(text)} ·" in decisions_text


@dataclass(frozen=True)
class Decision:
    id: str
    date: str
    text: str
    source: str                     # "discussion/<file>", "supersedes D-004", … (without the brackets)
    status: str = "active"          # active | revoked | superseded
    superseded_by: str | None = None
    changed: str = ""               # the date it was revoked or superseded


def parse_decision(line: str) -> Decision | None:
    m = _LINE_RE.match(line.rstrip("\n"))
    if not m:
        return None
    did, rest = m.groups()
    parts = rest.split(" · ")
    date, parts = parts[0], parts[1:]
    status, by, changed = "active", None, ""
    if parts and (sm := _STATUS_RE.match(parts[-1])):
        status = "superseded" if sm.group(2) else "revoked"
        by = sm.group(2)
        changed = parts[-1].split()[-1]
        parts = parts[:-1]
    source = ""
    if parts and parts[-1].startswith("(") and parts[-1].endswith(")"):
        source = parts[-1][1:-1]
        parts = parts[:-1]
    text = " · ".join(parts)
    if status != "active" and text.startswith("~~") and text.endswith("~~"):
        text = text[2:-2]
    return Decision(did, date, text, source, status, by, changed)


def parse_decisions(decisions_text: str) -> list[Decision]:
    """Every decision line in the file, in order."""
    return [d for line in decisions_text.splitlines() if (d := parse_decision(line))]


def _rewrite(cfg: Config, change: Callable[[str], tuple[str, str]]) -> str:
    """Apply `change(current) -> (new text, result)` to DECISIONS.md under the file lock."""
    path = cfg.decisions_file
    path.touch(exist_ok=True)
    with path.open("r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # the web UI and the CLI may both be changing decisions
        new, result = change(f.read())
        f.seek(0)
        f.write(new)
        f.truncate()
    return result


def _mark(current: str, did: str, mark: str) -> str:
    """Strike the active decision `did` through and add `mark` to its line."""
    did = did.strip().upper()
    if not _DID_RE.match(did):
        raise DecisionError(f"not a decision id: {did!r} (e.g. D-004)")
    lines = current.splitlines(keepends=True)
    for i, line in enumerate(lines):
        d = parse_decision(line)
        if d and d.id == did:
            if d.status != "active":
                raise DecisionError(f"{did} is already {d.status}")
            source = f" · ({d.source})" if d.source else ""
            end = "\n" if line.endswith("\n") else ""
            lines[i] = f"- **{did}** · {d.date} · ~~{d.text}~~{source} · {mark}{end}"
            return "".join(lines)
    raise DecisionError(f"no decision {did} in DECISIONS.md")


def revoke_decision(cfg: Config, did: str, now: datetime | None = None) -> str:
    """Mark a decision revoked; returns its id."""
    did = did.strip().upper()
    return _rewrite(cfg, lambda cur: (_mark(cur, did, f"REVOKED {session.today(now)}"), did))


def supersede_decision(cfg: Config, did: str, text: str, now: datetime | None = None) -> str:
    """Replace a decision with a new one (returns the new id); the old one is marked superseded."""
    did, text = did.strip().upper(), normalize(text)
    if not text:
        raise DecisionError("empty decision")

    def change(current: str) -> tuple[str, str]:
        if is_locked(current, text):
            raise DecisionError("already locked")
        new_id = next_id(current)
        marked = _mark(current, did, f"SUPERSEDED by {new_id} {session.today(now)}")
        if marked and not marked.endswith("\n"):
            marked += "\n"
        return marked + f"- **{new_id}** · {session.today(now)} · {text} · (supersedes {did})\n", new_id

    return _rewrite(cfg, change)


def lock_decision(cfg: Config, text: str, session_name: str, now: datetime | None = None) -> str:
    """Append one decision and return its id. Raises DecisionError if empty or already locked."""
    text = normalize(text)
    if not text:
        raise DecisionError("empty decision")
    path = cfg.decisions_file
    path.touch(exist_ok=True)
    with path.open("r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # the web UI and the CLI may both be locking decisions
        current = f.read()
        if is_locked(current, text):
            raise DecisionError("already locked")
        did = next_id(current)
        line = f"- **{did}** · {session.today(now)} · {text} · (discussion/{Path(session_name).name})\n"
        if current and not current.endswith("\n"):
            line = "\n" + line
        f.write(line)  # the read left the position at the end
    return did


def approve_interactive(cfg: Config, session_path: Path,
                        ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> list[str]:
    """Walk through the proposals of the session's last synthesis: y = lock, e = edit then lock,
    n = skip, q = stop. Returns the ids that were added."""
    syn = session.read_synthesis(session_path)
    if not syn or not syn.proposals:
        raise DecisionError(f"No 'PROPOSED:' lines in the last synthesis of {session_path.name}.")
    say(f"Proposals from discussion/{session_path.name}")
    added: list[str] = []
    for proposal in syn.proposals:
        say(f"\n  {proposal}")
        try:
            answer = ask("  Lock this? [y/e/n/q] ").strip().lower()
            if answer == "q":
                break
            if answer == "e":
                proposal = ask("  New wording: ")
            elif answer != "y":
                continue
        except EOFError:
            break
        try:
            did = lock_decision(cfg, proposal, session_path.name)
        except DecisionError as e:
            say(f"  ({e} — skipped)")
            continue
        say(f"  ✓ {did} added")
        added.append(did)
    say(f"\n{len(added)} decision(s) added to DECISIONS.md.")
    if added:
        say("Next: wr bible   (have Claude write them into the bible)")
    return added
