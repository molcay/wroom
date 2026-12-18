"""session.py: file format, open questions, slug and latest session."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from conftest import SESSION, SESSION_TR
from wroom import session as S

NOW = datetime(2026, 12, 17, 9, 5)


# --- header ------------------------------------------------------------------------------------

def test_create_session_header_and_name(tmp_path):
    p = S.create_session(tmp_path / "discussion", "Core premise: what's the conflict?", 3, "Claude", now=NOW)
    assert p.name == "2026-12-17-0905-core-premise-what-s-the-conflict.md"
    assert p.read_text() == ("# Session: Core premise: what's the conflict?\n\n"
                             "_Started 2026-12-17 · 3 rounds · opened by claude_\n\n")
    assert S.topic(p.read_text()) == "Core premise: what's the conflict?"


def test_create_session_never_overwrites(tmp_path):
    a = S.create_session(tmp_path, "Same", 1, "claude", now=NOW)
    b = S.create_session(tmp_path, "Same", 1, "gemini", now=NOW)
    assert a != b and b.name == "2026-12-17-0905-same-2.md"
    assert "opened by claude" in a.read_text()


# --- turns -------------------------------------------------------------------------------------

def test_turn_headings_use_an_em_dash(tmp_path):
    p = S.create_session(tmp_path, "T", 1, "gemini", now=NOW)
    S.append_turn(p, "Gemini", 1, "Opening.\n\n")
    S.append_turn(p, "Claude", 1, "Reply.")
    text = p.read_text()
    assert "\n### Gemini — round 1\n\nOpening.\n" in text
    assert text.endswith("\n### Claude — round 1\n\nReply.\n")
    assert S.turns(text) == [("Gemini", 1), ("Claude", 1)]


def test_append_turn_rejects_unknown_speakers(tmp_path):
    with pytest.raises(ValueError):
        S.append_turn(tmp_path / "x.md", "GPT", 1, "hi")


def test_turns_of_the_real_session(project_dir):
    ts = S.turns((project_dir / "discussion" / SESSION).read_text())
    assert ts == [(who, n) for n in range(1, 6) for who in ("Claude", "Gemini")]


# --- resume ------------------------------------------------------------------------------------

def test_continuation_with_a_note(tmp_path):
    p = tmp_path / "s.md"
    p.write_text("# Session: T\n")
    S.append_continuation(p, "Go darker.\nNo chosen one.", now=NOW)
    assert p.read_text() == ("# Session: T\n\n---\n\n## Continued 2026-12-17\n\n"
                             "### Showrunner note\n\nGo darker.\nNo chosen one.\n")


def test_continuation_without_a_note(tmp_path):
    p = tmp_path / "s.md"
    p.write_text("")
    S.append_continuation(p, "  ", now=NOW)
    assert p.read_text() == "\n---\n\n## Continued 2026-12-17\n"


@pytest.mark.parametrize("turns, first, next_round", [
    ([], "Claude", 1),
    ([("Claude", 1), ("Gemini", 1)], "Claude", 2),
    ([("Gemini", 1), ("Claude", 1)], "Gemini", 2),
    ([("Gemini", 1)], "Claude", 2),  # a bible review: Gemini spoke once
])
def test_resume_plan(turns, first, next_round):
    text = "# Session: T\n" + "".join(f"\n### {w} — round {n}\n\ntext\n" for w, n in turns)
    assert S.resume_plan(text) == S.ResumePlan(first=first, next_round=next_round)


def test_resume_plan_of_the_real_session(project_dir):
    plan = S.resume_plan((project_dir / "discussion" / SESSION).read_text())
    assert plan == S.ResumePlan(first="Claude", next_round=6)  # Gemini spoke last, in round 5


# --- synthesis ---------------------------------------------------------------------------------

SYN = """**Summary:** Two sentences.
More summary.

**Proposed decisions** (one per line):
- PROPOSED: Three valley states.
- **PROPOSED:** Ten-minute breaches.

**Still disputed** (both positions):
- Camera: iso vs third-person.

**Questions for the showrunner** (only things a human must decide):
- QUESTION: Tone?
* QUESTION:   Budget?

**Suggested next topic:** Factions."""


def test_parse_synthesis():
    syn = S.parse_synthesis(SYN)
    assert syn.proposals == ["Three valley states.", "Ten-minute breaches."]
    assert syn.questions == ["Tone?", "Budget?"]
    assert syn.blocks == [
        {"title": "Summary", "text": "Two sentences. More summary.", "items": []},
        {"title": "Still disputed", "text": "(both positions):", "items": ["Camera: iso vs third-person."]},
        {"title": "Suggested next topic", "text": "Factions.", "items": []},
    ]


def test_turn_level_tags_are_not_synthesis_markers():
    syn = S.parse_synthesis("- PROPOSED DECISION: x\n- QUESTION FOR SHOWRUNNER: y\nPROPOSED: not a list item")
    assert syn.proposals == [] and syn.questions == []


def test_append_synthesis_and_read_it_back(tmp_path):
    p = S.create_session(tmp_path, "T", 1, "claude", now=NOW)
    S.append_turn(p, "Claude", 1, "PROPOSED DECISION: turn-level, not a synthesis proposal.")
    S.append_synthesis(p, SYN)
    assert "\n## Synthesis\n\n**Summary:**" in p.read_text()
    syn = S.read_synthesis(p)
    assert syn.proposals == ["Three valley states.", "Ten-minute breaches."]


def test_last_synthesis_is_the_last_one_and_stops_at_the_next_turn(project_dir):
    text = (project_dir / "discussion" / SESSION).read_text()
    last = S.parse_synthesis(S.last_synthesis(text))
    assert len(last.proposals) == 15 and len(last.questions) == 5
    assert last.questions[0].startswith("Do you confirm the quiet-melancholy tone")
    # the first synthesis is followed directly by round 4 (no rule): it must stop there
    first = S.last_synthesis(text[: text.index("### Claude — round 4")] + "\n### Claude — round 4\n\nPROPOSED: x\n")
    assert first.endswith("The keepers' guild and the salvagers.")
    assert len(S.parse_synthesis(first).proposals) == 17


@pytest.mark.parametrize("end", ["\n---\n\n## Continued 2026-12-17\n", "\n### Showrunner note\n\nnote\n",
                                 "\n### Gemini — round 2\n\nx\n", "\n## Something else\n"])
def test_synthesis_section_ends(end):
    text = "## Synthesis\n\n- PROPOSED: inside\n" + end + "- PROPOSED: outside\n"
    assert S.parse_synthesis(S.last_synthesis(text)).proposals == ["inside"]


def test_no_synthesis():
    assert S.last_synthesis("# Session: T\n\n### Claude — round 1\n\nx\n") == ""


def test_turkish_copy_uses_ozet(project_dir):
    text = (project_dir / "discussion" / SESSION_TR).read_text()
    syn = S.parse_synthesis(S.last_synthesis(text))
    assert len(syn.proposals) == 15 and len(syn.questions) == 5  # markers stay in English
    assert S.last_synthesis(text, headings=("Synthesis",)) == ""


# --- open questions ----------------------------------------------------------------------------

def test_append_open_questions(project_dir):
    oq = project_dir / "OPEN_QUESTIONS.md"
    before = oq.read_text()
    S.append_open_questions(oq, "discussion/2026-12-17-0905-t.md", ["Tone?", "Budget?"])
    assert oq.read_text() == before + "\n### From discussion/2026-12-17-0905-t.md\n- [ ] Tone?\n- [ ] Budget?\n"


def test_no_questions_no_change(project_dir):
    oq = project_dir / "OPEN_QUESTIONS.md"
    before = oq.read_text()
    S.append_open_questions(oq, "discussion/x.md", [])
    assert oq.read_text() == before


# --- slug and latest session -------------------------------------------------------------------

@pytest.mark.parametrize("topic, slug", [
    ("Core premise and central conflict", "core-premise-and-central-conflict"),
    ("  What's   the BIG twist?!  ", "what-s-the-big-twist"),
    ("Gölge Çanı ve Işığın Borcu", "golge-cani-ve-isigin-borcu"),  # Turkish letters → ASCII
    ("Ünlü İnsanlar ÇOK", "unlu-insanlar-cok"),
    ("x" * 60, "x" * 50),
    ("a" * 49 + " b", "a" * 49),  # cut at 50, no trailing dash
    ("???", "session"),
])
def test_slugify(topic, slug):
    assert S.slugify(topic) == slug


def test_slug_fits_the_web_ui_file_name_rule():
    import re
    assert re.fullmatch(r"[A-Za-z0-9._-]+", S.slugify("Şölen: ‘quotes’ — dashes & ğüşıöç") + ".md")


def test_latest_session(tmp_path):
    d = tmp_path / "discussion"
    d.mkdir()
    assert S.latest_session(d) is None
    names = ["README.md", "2026-12-16-1415-a.md", "2026-12-17-0900-b.md", "2026-12-17-0900-b.tr.md"]
    for i, name in enumerate(["2026-12-16-1415-a.md", "2026-12-17-0900-b.md", "README.md", "2026-12-17-0900-b.tr.md"]):
        (d / name).write_text("x")
        os.utime(d / name, (1_000_000 + i, 1_000_000 + i))  # README and .tr.md are newest
    assert sorted(p.name for p in d.iterdir()) == sorted(names)
    assert S.latest_session(d).name == "2026-12-17-0900-b.md"


def test_translation_path(tmp_path):
    assert S.translation_path(tmp_path / "2026-x.md", "tr").name == "2026-x.tr.md"
    assert S.translation_path(tmp_path / "2026-x.md", "pt-BR").name == "2026-x.pt-BR.md"
    for copy in ("2026-x.tr.md", "2026-x.de.md", "2026-x.pt-BR.md"):
        assert S.translation_lang(tmp_path / copy) and S.english_source(tmp_path / copy) == tmp_path / "2026-x.md"
    assert S.translation_lang(tmp_path / "2026-x.md") is None and S.translation_lang(tmp_path / "README.md") is None


# --- resolving a session argument ---------------------------------------------------------------

def test_resolve_spellings_and_latest(project_dir, monkeypatch):
    target = (project_dir / "discussion" / SESSION).resolve()
    monkeypatch.chdir(project_dir.parent.parent)
    for arg in (SESSION, f"discussion/{SESSION}", f"projects/lantern-coast/discussion/{SESSION}", str(target)):
        assert S.resolve(arg, project_dir) == target, arg
    assert S.resolve(None, project_dir) == target


def test_resolve_prefers_this_project_over_the_current_folder(project_dir, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    (other / "projects" / "lantern-coast" / "discussion").mkdir(parents=True)
    (other / "projects" / "lantern-coast" / "discussion" / SESSION).write_text("someone else's")
    monkeypatch.chdir(other)
    assert S.resolve(f"projects/lantern-coast/discussion/{SESSION}", project_dir) == (project_dir / "discussion" / SESSION).resolve()


def test_resolve_refuses_files_outside_discussion(project_dir):
    with pytest.raises(S.SessionNotFound, match="is not a session"):
        S.resolve("BRIEF.md", project_dir)
    with pytest.raises(S.SessionNotFound, match="No such session file"):
        S.resolve("missing.md", project_dir)
