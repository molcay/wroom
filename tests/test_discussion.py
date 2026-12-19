"""wr session / wr resume (discussion.py): the discussion loop, resume, synthesis, open questions,
read-only agents in the project's folder, and the after-session step."""

from __future__ import annotations

import re
import shutil
from dataclasses import replace

import pytest

from conftest import SESSION
from wroom import discussion, session
from wroom.agents import AgentError


def headings(text: str) -> list[str]:
    return re.findall(r"^#{1,3} .*$|^---$|^_Started .*$", text, re.M)


def test_session_writes_the_whole_session(run_wr, project_dir, fake_agents):
    r = run_wr("session", "Glow economy", "2")
    assert r.code == 0, r.err
    [path] = [p for p in (project_dir / "discussion").glob("*-glow-economy.md")]
    text = path.read_text()
    assert headings(text) == [
        "# Session: Glow economy",
        "_Started %s · 2 rounds · opened by claude_" % session.today(),
        "### Claude — round 1", "### Gemini — round 1",
        "### Claude — round 2", "### Gemini — round 2",
        "## Synthesis",
    ]
    assert "Gemini fake turn for round 2." in text and "- PROPOSED: Lamp nights run about 10 minutes." in text
    # the turns and the synthesis are shown, the next steps point at wr
    assert "### Gemini — round 2" in r.out and "## Synthesis" in r.out
    assert f"wr approve {path.name}" in r.out and f"Saved: discussion/{path.name}" in r.out


def test_session_agents_are_read_only_and_run_in_the_workspace(run_wr, project_dir, fake_agents):
    run_wr("session", "Topic", "1")
    calls = fake_agents.calls()
    assert [c["bin"] for c in calls] == ["claude", "gemini", "claude"]  # turn, turn, synthesis
    assert {c["cwd"] for c in calls} == {str(project_dir)}
    for c in [c for c in calls if c["bin"] == "claude"]:
        argv = c["argv"]
        assert "--permission-mode" not in argv
        assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep"
    path = session.latest_session(project_dir / "discussion")
    turn_prompt = calls[0]["argv"][1]
    assert f"the whole session file discussion/{path.name}" in turn_prompt
    assert "It is your turn (round 1)" in turn_prompt and "Do NOT create or edit any files" in turn_prompt


def test_critic_first(run_wr, project_dir):
    run_wr("session", "Topic", "1", "--critic-first")
    text = session.latest_session(project_dir / "discussion").read_text()
    assert "opened by gemini" in text
    assert session.turns(text) == [("Gemini", 1), ("Claude", 1)]


def test_questions_go_to_open_questions(run_wr, project_dir):
    oq = project_dir / "OPEN_QUESTIONS.md"
    before = oq.read_text()
    run_wr("session", "Topic", "1")
    name = session.latest_session(project_dir / "discussion").name
    assert oq.read_text() == before + (f"\n### From discussion/{name}\n"
                                       "- [ ] Is the tone a quiet melancholy or a bright epic?\n"
                                       "- [ ] What is the monthly hosting budget?\n")


def test_resume_the_real_session_with_a_note(run_wr, project_dir):
    path = project_dir / "discussion" / SESSION
    original = path.read_text()
    r = run_wr("resume", f"discussion/{SESSION}", "1", "Go darker. No chosen one.")
    assert r.code == 0, r.err
    text = path.read_text()
    assert text.startswith(original)  # nothing before is touched
    added = text[len(original):]
    assert headings(added) == ["---", f"## Continued {session.today()}", "### Showrunner note",
                               "### Claude — round 6", "### Gemini — round 6", "## Synthesis"]
    assert "### Showrunner note\n\nGo darker. No chosen one.\n" in added


def test_resume_after_claude_spoke_last_starts_with_gemini(run_wr, project_dir):
    run_wr("session", "Topic", "1", "--critic-first")  # Gemini, Claude → Claude spoke last
    path = session.latest_session(project_dir / "discussion")
    run_wr("resume", "latest", "1")
    turns = session.turns(path.read_text())
    assert turns[2:] == [("Gemini", 2), ("Claude", 2)]
    assert "### Showrunner note" not in path.read_text()  # no note given


def test_resume_accepts_every_spelling_of_the_file(run_wr, project_dir):
    for spelling in (SESSION, f"discussion/{SESSION}", f"projects/lantern-coast/discussion/{SESSION}",
                     str(project_dir / "discussion" / SESSION)):
        assert run_wr("resume", spelling, "1").code == 0, spelling


def test_resume_a_missing_file(run_wr):
    r = run_wr("resume", "nope.md")
    assert r.code == 1 and "No such session file: nope.md" in r.err


def test_an_agent_failure_keeps_the_finished_turns(run_wr, project_dir, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FAIL", "agy")
    r = run_wr("session", "Topic", "2")
    assert r.code == 1 and "error: agy failed" in r.err
    path = session.latest_session(project_dir / "discussion")
    assert session.turns(path.read_text()) == [("Claude", 1)]
    assert f"wr resume {path.name}" in r.err


def test_bad_arguments(run_wr):
    assert run_wr("session", "  ", "1").code == 1
    assert run_wr("session", "Topic", "0").code == 1


# --- after the session --------------------------------------------------------------------------

def test_post_session_translates_then_records_every_part_summary_first(config, project_dir, fake_agents, fake_speech):
    path = session.create_session(config.discussion, "Fresh", 1, "claude")
    session.append_turn(path, "Claude", 1, "A turn.")
    session.append_synthesis(path, "**Summary:** short.\n- PROPOSED: x")
    discussion.post_session(replace(config, auto_translate=True, auto_audio=True), path)
    assert session.translation_path(path, "tr").read_text().startswith("# Oturum: Fresh")
    stem = path.name.removesuffix(".md")
    assert sorted(p.name for p in (config.audio / stem).iterdir()) == ["en.edge", "tr.edge"]
    clips = sorted(p.name.split(".")[0] for p in (config.audio / stem / "tr.edge").glob("*.mp3"))
    assert clips == ["01-oturum-fresh", "02-claude-1-tur", "03-ozet"]
    assert [c["text"].split(".")[0].strip() for c in fake_speech.calls] == \
        ["Synthesis", "Session: Fresh", "Claude, round 1", "Özet", "Oturum: Fresh", "Claude, 1"]


def test_post_session_failures_never_fail_the_session(config, project_dir, fake_agents, monkeypatch, capsys):
    from wroom import speech
    monkeypatch.setenv("FAKE_AGENT_FAIL", "claude")  # the translation fails
    path = project_dir / "discussion" / SESSION
    session.translation_path(path, "tr").unlink()
    discussion.post_session(replace(config, auto_translate=True, auto_audio=True), path)
    err = capsys.readouterr().err
    assert "Turkish translation failed" in err and "--lang tr" in err
    assert [p.name for p in (config.audio / path.stem).iterdir()] == ["en.edge"]  # audio still made, English only

    def broken(*a):
        raise speech.SpeechError("engine broke")
    shutil.rmtree(config.audio)  # else every clip is still there and nothing needs an engine
    monkeypatch.setitem(speech.SYNTH, "edge", broken)
    monkeypatch.setitem(speech.SYNTH, "piper", broken)
    discussion.post_session(replace(config, auto_translate=False, auto_audio=True), path)  # does not raise
    assert "audio failed" in capsys.readouterr().err


def test_post_session_respects_auto_flags(config, project_dir, fake_agents, fake_speech):
    path = project_dir / "discussion" / SESSION
    discussion.post_session(replace(config, auto_translate=False, auto_audio=False), path)
    assert fake_agents.calls() == [] and fake_speech.calls == []
    discussion.post_session(replace(config, auto_translate=False, auto_audio=True), path)
    assert fake_agents.calls() == [] and {c["lang"] for c in fake_speech.calls} == {"en"}


def test_session_api_raises_agent_errors(config, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FAIL", "claude")
    with pytest.raises(AgentError):
        discussion.run_session(config, "Topic", 1)


def test_resume_refuses_a_file_outside_the_workspace_without_writing(config, tmp_path):
    stranger = tmp_path / "elsewhere.md"
    stranger.write_text("# Session: not ours\n")
    with pytest.raises(ValueError):
        discussion.resume_session(config, stranger, 1)
    assert stranger.read_text() == "# Session: not ours\n"
