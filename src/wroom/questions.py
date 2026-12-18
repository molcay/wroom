"""Open questions: the synthesis's questions for the showrunner, collected in OPEN_QUESTIONS.md.

    ### From discussion/<session file>
    - [ ] <question>
    - [x] <question>
      - Answer (2026-12-20): <answer, further lines indented by four spaces>
    - [x] <question>
      - Dismissed (2026-12-20)

A question is never deleted: answering or dismissing it ticks it and adds a line under it.
Its id is its place among the question lines of the file (from 1); new questions are only ever
appended, so ids don't move. The CLI (`wr questions`) and the web UI share these functions.
"""

from __future__ import annotations

import fcntl
import re
from dataclasses import dataclass
from datetime import datetime

from wroom import session
from wroom.config import Config

_FROM_RE = re.compile(r"^### From (.+?)\s*$")
_QUESTION_RE = re.compile(r"^- \[([ xX])\] (.*)$")
_DONE_RE = re.compile(r"^  - (Answer|Dismissed) \(([^)]*)\)(?::\s?(.*))?$")
_MARKER_RE = re.compile(r"^(?:-\s+)?(?:QUESTION FOR SHOWRUNNER|QUESTION):\s*")


class QuestionError(Exception):
    pass


@dataclass(frozen=True)
class OpenQuestion:
    id: int
    source: str        # "discussion/<file>" from the heading above it ("" if none)
    text: str          # without the "- QUESTION:" marker some older files keep
    status: str        # open | answered | dismissed
    answer: str = ""
    date: str = ""     # when it was answered or dismissed


def clean(text: str) -> str:
    """A question's words, without list dashes or the QUESTION: marker, on one line."""
    return " ".join(_MARKER_RE.sub("", text.strip()).split())


def parse_questions(text: str) -> list[OpenQuestion]:
    out: list[OpenQuestion] = []
    source = ""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if m := _FROM_RE.match(line):
            source = m.group(1)
            continue
        m = _QUESTION_RE.match(line)
        if not m:
            continue
        status, answer, date = ("open" if m.group(1) == " " else "answered"), "", ""
        if i < len(lines) and (d := _DONE_RE.match(lines[i])):
            status, date = ("answered" if d.group(1) == "Answer" else "dismissed"), d.group(2)
            parts = [d.group(3) or ""]
            i += 1
            while i < len(lines) and lines[i].startswith("    "):
                parts.append(lines[i][4:])
                i += 1
            answer = "\n".join(parts).strip()
        out.append(OpenQuestion(len(out) + 1, source, clean(m.group(2)), status, answer, date))
    return out


def read_questions(cfg: Config) -> list[OpenQuestion]:
    p = cfg.open_questions_file
    return parse_questions(p.read_text(encoding="utf-8")) if p.exists() else []


def _close(text: str, qid: int, done: str) -> str:
    """Tick open question `qid` and put `done` (its indented lines) under it."""
    lines = text.splitlines(keepends=True)
    n = 0
    for i, line in enumerate(lines):
        m = _QUESTION_RE.match(line.rstrip("\n"))
        if not m:
            continue
        n += 1
        if n != qid:
            continue
        if m.group(1) != " ":
            raise QuestionError(f"question {qid} is already answered or dismissed")
        lines[i] = "- [x] " + m.group(2) + "\n"
        lines.insert(i + 1, done)
        return "".join(lines)
    raise QuestionError(f"no question {qid} in OPEN_QUESTIONS.md")


def _rewrite(cfg: Config, change) -> None:
    path = cfg.open_questions_file
    if not path.exists():
        raise QuestionError("OPEN_QUESTIONS.md has no questions yet")
    with path.open("r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # a session may be appending questions at the same time
        new = change(f.read())
        f.seek(0)
        f.write(new)
        f.truncate()


def _answer_lines(answer: str, now: datetime | None) -> str:
    first, *rest = answer.strip().splitlines() or [""]
    return f"  - Answer ({session.today(now)}): {first}\n" + "".join(f"    {line}\n" for line in rest)


def answer_question(cfg: Config, qid: int, answer: str, now: datetime | None = None) -> None:
    if not answer.strip():
        raise QuestionError("empty answer")
    _rewrite(cfg, lambda text: _close(text, qid, _answer_lines(answer, now)))


def dismiss_question(cfg: Config, qid: int, now: datetime | None = None) -> None:
    _rewrite(cfg, lambda text: _close(text, qid, f"  - Dismissed ({session.today(now)})\n"))


def record_answers(cfg: Config, source: str, answers: list[tuple[str, str]],
                   now: datetime | None = None) -> list[int]:
    """Mark the questions answered by text (as the synthesis words them), preferring those from
    `source` ("discussion/<file>"). Questions not in OPEN_QUESTIONS.md, or already closed, are
    skipped. Returns the ids answered."""
    if not cfg.open_questions_file.exists():
        return []
    done: list[int] = []

    def change(text: str) -> str:
        for question, answer in answers:
            if not answer.strip():
                continue
            want = clean(question)
            open_ = [q for q in parse_questions(text) if q.status == "open" and q.text == want]
            open_.sort(key=lambda q: q.source != source)
            if open_:
                text = _close(text, open_[0].id, _answer_lines(answer, now))
                done.append(open_[0].id)
        return text

    _rewrite(cfg, change)
    return done


def answers_note(answers: list[tuple[str, str]], note: str = "") -> str:
    """The showrunner note a resume gets: the answers, then anything else."""
    parts = [f"- Q: {clean(q)}\n  A: {a.strip()}" for q, a in answers if a.strip()]
    msg = "Answers from the showrunner:\n" + "\n".join(parts) if parts else ""
    if note.strip():
        msg += ("\n\n" if msg else "") + note.strip()
    return msg
