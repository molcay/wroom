"""Session files: `<project>/discussion/YYYY-MM-DD-HHMM-<slug>.md`.

The format is parsed by the web UI, approve, listen and translate:

    # Session: <topic>

    _Started <date> · <n> rounds · opened by <claude|gemini>_

    ### Claude — round 1
    …
    ### Gemini — round 1
    …
    ## Synthesis
    **Summary:** …
    - PROPOSED: …
    - QUESTION: …

    ---

    ## Continued <date>

    ### Showrunner note

    <note>

    ### Gemini — round 2
    …
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from wroom.config import AGENT_NAMES

CLAUDE, GEMINI = "Claude", "Gemini"
SPEAKERS = tuple(AGENT_NAMES.values())  # any agent can fill a seat: Claude, Gemini, Codex

TURN_RE = re.compile(r"^### (%s) — round (\d+)\s*$" % "|".join(SPEAKERS), re.M)
TOPIC_RE = re.compile(r"^# Session: (.+?)\s*$", re.M)
SYNTHESIS_HEADINGS = ("Synthesis", "Özet", "Sentez")  # English, and the Turkish copy's headings
_PROPOSED_RE = re.compile(r"^\s*[-*]\s+(?:\*\*)?PROPOSED:(?:\*\*)?\s*(.+?)\s*$")
_QUESTION_RE = re.compile(r"^\s*[-*]\s+(?:\*\*)?QUESTION:(?:\*\*)?\s*(.+?)\s*$")
_BLOCK_RE = re.compile(r"^\*\*(.+?)\*\*:?\s*(.*)$")


# --- names and times ---------------------------------------------------------------------------

_TR_ASCII = str.maketrans({"ı": "i", "İ": "i", "ğ": "g", "Ğ": "g", "ş": "s", "Ş": "s",
                           "ç": "c", "Ç": "c", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u"})


def slugify(topic: str, max_len: int = 50) -> str:
    """Lowercase; everything but a-z and 0-9 becomes '-'; at most 50 characters.

    Letters with accents are reduced to plain ASCII first ("Gölge Çanı" → "golge-cani"), so the
    name stays inside the web UI's allowed file-name characters.
    """
    s = unicodedata.normalize("NFKD", topic.translate(_TR_ASCII))
    s = s.encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:max_len].rstrip("-") or "session"


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y-%m-%d-%H%M")


def today(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y-%m-%d")


# A translated copy: <session>.<code>.md, e.g. x.tr.md or x.pt-BR.md. Session names have no dots
# before .md (a date and a slug), so the second-to-last part is always a language code.
_COPY_RE = re.compile(r"^(?P<stem>[^.]+)\.(?P<lang>[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?)\.md$")


def translation_lang(path: Path) -> str | None:
    """The language code of a translated copy, or None for an English session."""
    m = _COPY_RE.match(path.name)
    return m.group("lang") if m else None


def english_source(path: Path) -> Path:
    """Accept the English session or any of its translated copies and return the English one."""
    m = _COPY_RE.match(path.name)
    return path.with_name(m.group("stem") + ".md") if m else path


def session_files(discussion: Path) -> list[Path]:
    """The English sessions in discussion/: *.md except README.md and the translated copies."""
    return [p for p in discussion.glob("*.md") if p.name != "README.md" and not translation_lang(p)]


def latest_session(discussion: Path) -> Path | None:
    """The newest English session."""
    files = session_files(discussion)
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


class SessionNotFound(Exception):
    pass


def resolve(arg: str | None, project: Path) -> Path:
    """A session file from a command-line argument, or the newest session if none is given.

    Accepts "x.md", "discussion/x.md", "projects/<name>/discussion/x.md" (looked up in this project
    and its home first), an absolute path, or a path from the current folder. The file must be in
    the project's discussion/: nothing outside it is ever written to.
    """
    discussion = (project / "discussion").resolve()
    if not arg:
        latest = latest_session(discussion)
        if latest is None:
            raise SessionNotFound(f"No session files in {discussion}.")
        return latest
    p = Path(arg).expanduser()
    candidates = [p] if p.is_absolute() else [discussion / p, project / p, project.parent.parent / p, p]
    for candidate in candidates:
        if candidate.is_file():
            found = candidate.resolve()
            if found.parent != discussion:
                raise SessionNotFound(f"{arg} is not a session in {discussion}")
            return found
    raise SessionNotFound(f"No such session file: {arg}")


def translation_path(session: Path, lang: str) -> Path:
    return session.with_name(session.name.removesuffix(".md") + f".{lang}.md")


# --- writing -----------------------------------------------------------------------------------

def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(text)


def _body(text: str) -> str:
    return text.strip("\n") + "\n"


def create_session(discussion: Path, topic: str, rounds: int | None, opener: str,
                   now: datetime | None = None, slug: str | None = None) -> Path:
    """Start a new session file and return its path. Never overwrites an existing session.
    `rounds=None` leaves the round count out of the header (a bible review has none)."""
    discussion.mkdir(parents=True, exist_ok=True)
    base = f"{stamp(now)}-{slug or slugify(topic)}"
    path, n = discussion / f"{base}.md", 2
    while path.exists():
        path, n = discussion / f"{base}-{n}.md", n + 1
    count = f" · {rounds} rounds" if rounds is not None else ""
    path.write_text(f"# Session: {topic}\n\n_Started {today(now)}{count} · opened by {opener.lower()}_\n\n",
                    encoding="utf-8")
    return path


def append_turn(path: Path, speaker: str, round_no: int, text: str) -> None:
    if speaker not in SPEAKERS:
        raise ValueError(f"speaker must be one of {', '.join(SPEAKERS)}, got {speaker!r}")
    _append(path, f"\n### {speaker} — round {round_no}\n\n{_body(text)}")


def append_continuation(path: Path, note: str = "", now: datetime | None = None) -> None:
    """Mark a resume: a rule, '## Continued <date>' and the showrunner's note, if any."""
    text = f"\n---\n\n## Continued {today(now)}\n"
    if note.strip():
        text += f"\n### Showrunner note\n\n{_body(note)}"
    _append(path, text)


def append_synthesis(path: Path, text: str) -> None:
    _append(path, f"\n## Synthesis\n\n{_body(text)}")


def append_open_questions(open_questions: Path, source: str, questions: list[str]) -> None:
    """Add the synthesis's questions to OPEN_QUESTIONS.md under '### From <source>'."""
    if not questions:
        return
    lines = "".join(f"- [ ] {q}\n" for q in questions)
    _append(open_questions, f"\n### From {source}\n{lines}")


# --- reading -----------------------------------------------------------------------------------

def topic(text: str) -> str | None:
    m = TOPIC_RE.search(text)
    return m.group(1) if m else None


def turns(text: str) -> list[tuple[str, int]]:
    """Every turn heading in order: [("Claude", 1), ("Gemini", 1), …]."""
    return [(m.group(1), int(m.group(2))) for m in TURN_RE.finditer(text)]


@dataclass(frozen=True)
class ResumePlan:
    first: str        # who speaks first now: whoever did NOT speak last
    next_round: int   # the round number the next turn gets


def resume_plan(text: str, lead: str = CLAUDE, critic: str = GEMINI) -> ResumePlan:
    """How to continue a session: round numbers carry on, speakers keep alternating.
    `lead` and `critic` are the names of the agents in the seats now: the critic goes first only
    when the lead spoke last (so a session from before a seat changed hands opens with the lead)."""
    ts = turns(text)
    if not ts:
        return ResumePlan(first=lead, next_round=1)
    last = ts[-1][0]
    return ResumePlan(first=critic if last == lead else lead, next_round=max(n for _, n in ts) + 1)


def _is_section_end(line: str) -> bool:
    return bool(re.match(r"^#{1,2} ", line) or TURN_RE.match(line)
                or line.startswith("### Showrunner note") or re.match(r"^---\s*$", line))


def last_synthesis(text: str, headings: tuple[str, ...] = SYNTHESIS_HEADINGS) -> str:
    """The body of the last synthesis section: from its heading to the next turn, rule or
    top-level heading (a session can be resumed after a synthesis). Empty if there is none."""
    pattern = re.compile(r"^## (?:%s)\s*$" % "|".join(map(re.escape, headings)), re.M)
    starts = [m.end() for m in pattern.finditer(text)]
    if not starts:
        return ""
    body = []
    for line in text[starts[-1]:].split("\n")[1:]:
        if _is_section_end(line):
            break
        body.append(line)
    return "\n".join(body).strip("\n")


@dataclass
class Synthesis:
    text: str
    proposals: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    blocks: list[dict] = field(default_factory=list)  # other bold-headed blocks: {"title", "text", "items"}


def parse_synthesis(body: str) -> Synthesis:
    """Pull `- PROPOSED:` and `- QUESTION:` lines out of a synthesis, and split the rest into its
    bold-headed blocks (**Summary:**, **Still disputed** …) the way the web UI shows them."""
    syn = Synthesis(text=body)
    current: dict | None = None
    marker_blocks: set[int] = set()  # blocks whose items were proposals or questions
    for line in body.split("\n"):
        m_prop, m_q = _PROPOSED_RE.match(line), _QUESTION_RE.match(line)
        if m_prop or m_q:
            (syn.proposals if m_prop else syn.questions).append((m_prop or m_q).group(1))
            if current is not None:
                marker_blocks.add(id(current))
            continue
        s = line.strip()
        block = _BLOCK_RE.match(s)
        if block and not s.startswith(("- ", "* ")):
            current = {"title": block.group(1).rstrip(":").strip(), "text": block.group(2).strip(), "items": []}
            syn.blocks.append(current)
        elif current is not None and s:
            if s.startswith(("- ", "* ")):
                current["items"].append(s[2:].strip())
            else:
                current["text"] = f"{current['text']} {s}".strip()
    # blocks that held proposals or questions are represented by those two lists instead
    syn.blocks = [b for b in syn.blocks if id(b) not in marker_blocks and (b["items"] or b["text"])]
    return syn


def read_synthesis(path: Path) -> Synthesis | None:
    body = last_synthesis(path.read_text(encoding="utf-8"))
    return parse_synthesis(body) if body else None


# --- parts: what translation and audio are made of ----------------------------------------------

_SPEAKER_HEAD = re.compile(r"^### (%s) — " % "|".join(SPEAKERS))   # "round" may be translated
_SYNTHESIS_HEAD = re.compile(r"^## (?:%s)\s*$" % "|".join(map(re.escape, SYNTHESIS_HEADINGS)))
_RULE = re.compile(r"^---\s*$")


def _opens_continuation(lines: list[str], i: int) -> bool:
    """A rule whose next non-blank line is a '## ' heading: '---' + '## Continued <date>'."""
    for line in lines[i + 1:]:
        if line.strip():
            return line.startswith("## ")
    return False


def split_parts(text: str) -> list[str]:
    """A session, or a translated copy, cut where its parts begin: each turn, each synthesis and
    each continuation (the rule, '## Continued …' and the showrunner's note). What comes before the
    first is the opening. Sessions only grow at the end, so the parts already there never change:
    translations and audio are kept part by part. "".join(parts) gives the text back."""
    lines = text.splitlines(keepends=True)
    starts = [0] + [i for i, line in enumerate(lines) if i and (
        _SPEAKER_HEAD.match(line) or _SYNTHESIS_HEAD.match(line)
        or (_RULE.match(line) and _opens_continuation(lines, i)))]
    parts = ["".join(lines[a:b]) for a, b in zip(starts, starts[1:] + [len(lines)])]
    return [p for p in parts if p]


def part_kind(part: str) -> str:
    """'opening', 'synthesis', 'continued', or the speaker's name for a turn."""
    first = next((line for line in part.splitlines() if line.strip()), "")
    if m := _SPEAKER_HEAD.match(first):
        return m.group(1)
    if _SYNTHESIS_HEAD.match(first):
        return "synthesis"
    if _RULE.match(first):
        return "continued"
    return "opening"


def part_title(part: str) -> str:
    """The part's first heading without the #s ("Claude — round 2", "Özet"), else ''."""
    m = re.search(r"^#{1,6}\s+(.+?)\s*$", part, re.M)
    return m.group(1) if m else ""


def part_key(part: str) -> str:
    """Identifies a part's content (surrounding blank lines don't count)."""
    return hashlib.sha256(part.strip().encode("utf-8")).hexdigest()[:12]
