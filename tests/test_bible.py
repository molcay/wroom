"""wr bible, wr review, wr ask."""

from __future__ import annotations

from wroom import session


def test_bible_update_is_the_only_editing_call_then_gemini_reviews(run_wr, project_dir, fake_agents):
    r = run_wr("bible", "focus on factions")
    assert r.code == 0, r.err
    claude, gemini = fake_agents.calls()
    assert claude["argv"][-4:] == ["--allowedTools", "Read,Glob,Grep,Edit,Write", "--permission-mode", "acceptEdits"]
    assert "Focus for this pass: focus on factions" in claude["argv"][1]
    assert gemini["bin"] == "gemini" and gemini["tty"]
    assert (project_dir / "bible" / "CHANGELOG.md").exists()
    assert "Changed: bible/CHANGELOG.md" in r.out


def test_bible_without_review(run_wr, fake_agents):
    assert run_wr("bible", "--no-review").code == 0
    assert [c["bin"] for c in fake_agents.calls()] == ["claude"]
    assert "Focus for this pass" not in fake_agents.calls()[0]["argv"][1]


def test_review_writes_a_session_you_can_resume(run_wr, project_dir, fake_agents):
    r = run_wr("review")
    assert r.code == 0, r.err
    path = session.latest_session(project_dir / "discussion")
    assert path.name.endswith("-bible-review.md")
    text = path.read_text()
    assert text.startswith("# Session: Bible review — fix contradictions and gaps\n\n"
                           f"_Started {session.today()} · opened by gemini_\n")
    assert session.turns(text) == [("Gemini", 1)]
    assert "QUESTION FOR SHOWRUNNER:" in text
    assert f"wr resume {path.name} 2" in r.out
    # and it can be discussed: Claude answers in round 2
    assert run_wr("resume", path.name, "1").code == 0
    assert session.turns(path.read_text())[1:] == [("Claude", 2), ("Gemini", 2)]


def test_ask_prints_gemini_answer(run_wr, fake_agents):
    r = run_wr("ask", "Is the Glow drain too fast?")
    assert r.code == 0 and r.out.startswith("Gemini fake turn")
    prompt = fake_agents.calls()[0]["argv"][1]
    assert prompt.endswith("\n\nIs the Glow drain too fast?") and "Do NOT edit any files" in prompt


def test_ask_reads_stdin(run_wr, fake_agents):
    assert run_wr("ask", stdin="A long question\nover two lines\n").code == 0
    assert fake_agents.calls()[0]["argv"][1].endswith("A long question\nover two lines")


def test_ask_needs_a_question(run_wr):
    r = run_wr("ask")
    assert r.code == 1 and "Usage: wr ask" in r.err
