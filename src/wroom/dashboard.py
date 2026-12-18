"""Where a project stands, and the next step to suggest: `wr next` and the web UI's dashboard.

The steps, in the order they are suggested (each only when it applies):
  1. brief      fewer than half of the brief's sections are filled in
  2. proposals  the newest session's synthesis has proposals not locked yet
  3. questions  open questions in OPEN_QUESTIONS.md
  4. bible      DECISIONS.md changed after the newest file in bible/
  5. topic      the topic the newest synthesis suggests, else the first one of the project
                type's plan no session has covered yet
"""

from __future__ import annotations

import re
from pathlib import Path

from wroom import brief, questions, session
from wroom.config import Config
from wroom.decisions import is_locked, parse_decisions

_WORD_RE = re.compile(r"[\w']+")


def _words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.casefold()) if len(w) > 3}


def covers(session_topic: str, plan_topic: str) -> bool:
    """A session covers a plan topic when it shares most (60%) of its longer words."""
    want = _words(plan_topic)
    return bool(want) and len(want & _words(session_topic)) >= 0.6 * len(want)


def _newest_mtime(folder: Path) -> float:
    times = [p.stat().st_mtime for p in folder.rglob("*") if p.is_file()] if folder.is_dir() else []
    return max(times, default=0.0)


def dashboard(cfg: Config) -> dict:
    ptype = cfg.type
    sessions = sorted(session.session_files(cfg.discussion), key=lambda p: p.stat().st_mtime, reverse=True) \
        if cfg.discussion.is_dir() else []
    topics = {p.name: session.topic(p.read_text(encoding="utf-8", errors="replace")) or p.stem for p in sessions}

    brief_text = cfg.brief_file.read_text(encoding="utf-8", errors="replace") if cfg.brief_file.exists() else ""
    form = brief.form(brief_text, ptype)
    decisions_text = cfg.decisions_file.read_text(encoding="utf-8") if cfg.decisions_file.exists() else ""
    active = [d for d in parse_decisions(decisions_text) if d.status == "active"]
    open_qs = [q for q in questions.read_questions(cfg) if q.status == "open"]

    plan = []
    for title in ptype.topics:
        done = [name for name, t in topics.items() if covers(t, title)]
        plan.append({"title": title, "sessions": done})

    latest = sessions[0] if sessions else None
    pending, suggested = [], ""
    if latest:
        body = session.last_synthesis(latest.read_text(encoding="utf-8", errors="replace"))
        if body:
            syn = session.parse_synthesis(body)
            pending = [p for p in syn.proposals if not is_locked(decisions_text, p)]
            nxt = next((b for b in syn.blocks if re.search(r"next topic", b["title"], re.I)), None)
            suggested = " ".join((nxt or {}).get("text", "").split()) if nxt else ""

    steps = []
    if form["filled"] * 2 < form["total"]:
        steps.append({"kind": "brief", "text": f"Fill in the brief: {form['filled']} of {form['total']} sections so far. "
                                               "Both agents read it every turn."})
    if pending:
        steps.append({"kind": "proposals", "file": latest.name,
                      "text": f"Lock or skip the {len(pending)} proposal(s) from “{topics[latest.name]}”."})
    if open_qs:
        steps.append({"kind": "questions", "text": f"Answer the {len(open_qs)} open question(s)."})
    if decisions_text and active and cfg.decisions_file.stat().st_mtime > _newest_mtime(cfg.project_dir / "bible"):
        steps.append({"kind": "bible", "text": "Update the bible: decisions changed since it was last written."})
    upcoming = next((t["title"] for t in plan if not t["sessions"]), "")
    topic = (suggested or upcoming).rstrip(".")
    if topic:
        why = "the last session suggested it" if suggested else "next in the topic plan"
        steps.append({"kind": "topic", "topic": topic, "text": f"Start a session: {topic} ({why})."})

    return {
        "type": {"key": ptype.key, "name": ptype.name},
        "brief": {"filled": form["filled"], "total": form["total"]},
        "sessions": len(sessions),
        "decisions": len(active),
        "questions": len(open_qs),
        "pending": {"file": latest.name if latest else None, "proposals": pending},
        "plan": plan,
        "steps": steps,
    }
