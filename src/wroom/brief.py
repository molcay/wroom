"""BRIEF.md as a form: read its sections into values and write values back, losing nothing.

BRIEF.md stays the only copy: the agents read it, and it can be edited by hand at any time. The
project type (project_types.py) says which `## ` sections the form shows. Reading a section drops
its *hint* line and a lone TBD (they mean "empty"); writing an empty section puts them back.
Writing only rewrites the sections whose values changed: everything else (the title, the
preamble, sections the type doesn't know, a section's exact wording) stays as it was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from wroom.project_types import BriefSection, ProjectType

_HEADING_RE = re.compile(r"^## (.+?)\s*$")
_FIELD_RE = re.compile(r"^\s*[-*]\s+(.+?):\s*(.*?)\s*$")
_EMPTY = {"", "tbd"}


@dataclass
class Doc:
    head: str                                        # everything before the first section, as written
    sections: list[list[str]] = field(default_factory=list)  # [title, body] in order; body without edge blank lines


def _norm(title: str) -> str:
    return " ".join(title.split()).casefold()


def parse(text: str) -> Doc:
    head: list[str] = []
    sections: list[list] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEADING_RE.match(line)
        if m:
            sections.append([m.group(1), []])
        elif sections:
            sections[-1][1].append(line)
        else:
            head.append(line)
    return Doc("\n".join(head).strip("\n"), [[t, "\n".join(b).strip("\n")] for t, b in sections])


def render(doc: Doc) -> str:
    parts = [doc.head] if doc.head else []
    parts += [f"## {t}\n{b}" if b else f"## {t}" for t, b in doc.sections]
    return "\n\n".join(parts) + "\n"


def blank(ptype: ProjectType, name: str) -> str:
    """A new project's BRIEF.md."""
    head = f"# {ptype.title.format(name=name)}" + (f"\n\n{ptype.preamble}" if ptype.preamble else "")
    return render(Doc(head, [[s.title, _body(s, {})] for s in ptype.brief]))


# --- one section --------------------------------------------------------------------------------

def _values(s: BriefSection, body: str) -> dict:
    """What the form shows for a section: {"value"} or {"values": {label: …}, "notes"}."""
    if s.fields:
        wanted = {_norm(f): f for f in s.fields}
        values = {f: "" for f in s.fields}
        notes = []
        for line in body.splitlines():
            m = _FIELD_RE.match(line)
            if m and _norm(m.group(1)) in wanted:
                v = m.group(2)
                values[wanted[_norm(m.group(1))]] = "" if v.casefold() in _EMPTY else v
            else:
                notes.append(line)
        return {"values": values, "notes": "\n".join(notes).strip()}
    hint = f"*{s.hint}*" if s.hint else None
    text = "\n".join(line for line in body.splitlines() if line.strip() != hint).strip()
    return {"value": "" if text.casefold() in _EMPTY or text == s.placeholder.strip() else text}


def _body(s: BriefSection, posted: dict) -> str:
    """A section's Markdown from form values (empty ones get the placeholder back)."""
    if s.fields:
        values = posted.get("values") or {}
        lines = [f"- {f}: {_one_line(values.get(f)) or 'TBD'}" for f in s.fields]
        notes = str(posted.get("notes") or "").strip()
        return "\n".join(lines) + (f"\n\n{notes}" if notes else "")
    return str(posted.get("value") or "").strip() or s.placeholder


def _one_line(v: object) -> str:
    return " ".join(str(v or "").split())


def _same(s: BriefSection, body: str, posted: dict) -> bool:
    have = _values(s, body)
    if s.fields:
        values = posted.get("values") or {}
        return all(have["values"][f] == _one_line(values.get(f)) for f in s.fields) \
            and have["notes"] == str(posted.get("notes") or "").strip()
    return have["value"] == str(posted.get("value") or "").strip()


# --- the whole form -----------------------------------------------------------------------------

def form(text: str, ptype: ProjectType) -> dict:
    """The form for a brief: the type's sections in its order, then the sections it doesn't know."""
    doc = parse(text)
    bodies = {_norm(t): b for t, b in reversed(doc.sections)}  # the first of two same headings wins
    known = {_norm(s.title) for s in ptype.brief}
    out = []
    for s in ptype.brief:
        entry = {"title": s.title, "hint": s.hint, "fields": list(s.fields), "custom": False,
                 **_values(s, bodies.get(_norm(s.title), ""))}
        entry["filled"] = bool(entry.get("value") or any(entry.get("values", {}).values()) or entry.get("notes"))
        out.append(entry)
    for t, b in doc.sections:
        if _norm(t) not in known:
            out.append({"title": t, "hint": "", "fields": [], "custom": True, "value": b, "filled": bool(b.strip())})
    filled = sum(e["filled"] for e in out if not e["custom"])
    return {"sections": out, "filled": filled, "total": len(ptype.brief)}


def apply(text: str, ptype: ProjectType, posted: list[dict]) -> str:
    """BRIEF.md with the form's values written in. Sections not posted, and posted ones whose
    values didn't change, keep their text exactly; a known section missing from the file is added."""
    doc = parse(text)
    types = {_norm(s.title): s for s in ptype.brief}
    for p in posted:
        if not isinstance(p, dict):
            continue
        key = _norm(str(p.get("title") or ""))
        place = next((sec for sec in doc.sections if _norm(sec[0]) == key), None)
        s = types.get(key)
        if s is None:  # a section of the user's own: its text as given
            if place is not None:
                place[1] = str(p.get("value") or "").strip("\n")
            continue
        if place is None:
            doc.sections.append([s.title, _body(s, p)])
        elif not _same(s, place[1], p):
            place[1] = _body(s, p)
    return render(doc)
