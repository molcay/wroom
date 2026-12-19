"""Seats: which agent leads and which critiques, and Codex as one of them."""

from __future__ import annotations

from dataclasses import replace

import pytest

from conftest import SESSION
from wroom import agents, bible, discussion, session, speech
from wroom.config import Config, ConfigError
from wroom.home import ProjectError, init_home, new_project


@pytest.fixture
def codex_room(config):
    """The sample project with Codex leading and Claude critiquing."""
    return replace(config, lead_agent="codex", critic_agent="claude")


def _arg(argv, flag):
    return argv[argv.index(flag) + 1]


# --- Codex -------------------------------------------------------------------------------------

def test_codex_read_only_call(config, fake_agents):
    out = agents.ask(config, "codex", "You are Codex. It is your turn (round 3).")
    assert out.startswith("Codex fake turn for round 3.")
    assert "[codex] thinking" not in out  # the reply comes from --output-last-message, not stdout
    [call] = fake_agents.calls()
    argv = call["argv"]
    assert call["bin"] == "codex" and argv[0] == "exec" and _arg(argv, "--sandbox") == "read-only"
    assert "--skip-git-repo-check" in argv and argv[-2:] == ["--", "You are Codex. It is your turn (round 3)."]
    assert "--model" not in argv and call["cwd"] == str(config.project_dir)


def test_codex_edit_and_model(config, fake_agents):
    agents.ask(replace(config, codex_model="gpt-5-codex"), "codex", bible.update_prompt(config), edit=True)
    argv = fake_agents.calls()[0]["argv"]
    assert _arg(argv, "--sandbox") == "workspace-write" and _arg(argv, "--model") == "gpt-5-codex"
    assert (config.project_dir / "bible" / "CHANGELOG.md").exists()


def test_codex_missing_or_failing(config, fake_agents, monkeypatch):
    with pytest.raises(agents.AgentError, match="Install the Codex CLI"):
        agents.ask(replace(config, codex_bin="no-such-codex"), "codex", "hi")
    monkeypatch.setenv("FAKE_AGENT_FAIL", "codex")
    with pytest.raises(agents.AgentError, match="codex failed"):
        agents.ask(config, "codex", "hi")


def test_gemini_is_never_asked_to_edit(config, fake_agents):
    with pytest.raises(agents.AgentError, match="can't be asked to edit"):
        agents.ask(config, "gemini", "edit something", edit=True)
    assert fake_agents.calls() == []


# --- settings ----------------------------------------------------------------------------------

@pytest.mark.parametrize("roles, match", [
    ('lead_agent = "gemini"\ncritic_agent = "claude"', "the lead edits the bible"),
    ('lead_agent = "gemini"', "both 'gemini'"),
    ('critic_agent = "claude"', "both 'claude'"),
    ('critic_agent = "gpt"', "critic_agent must be claude, gemini or codex"),
])
def test_seats_are_checked(tmp_path, roles, match):
    home, _ = init_home(tmp_path / "home")
    dest = new_project(home, "S")
    (dest / "project.toml").write_text(f'format = 1\nname = "S"\n[roles]\n{roles}\n')
    with pytest.raises(ConfigError, match=match):
        Config.from_env({}, home=home)


def test_new_project_with_other_seats(tmp_path):
    home, _ = init_home(tmp_path / "home")
    dest = new_project(home, "Swapped", lead="codex", critic="claude")
    roles = (dest / "ROLES.md").read_text()
    assert "## Codex — Lead Writer" in roles and "## Claude — Critic" in roles and "Claude's critique" in roles
    cfg = Config.from_env({}, home=home)
    assert (cfg.lead_agent, cfg.critic_agent, cfg.lead_name, cfg.critic_name) == ("codex", "claude", "Codex", "Claude")
    for lead, critic, match in (("gemini", "claude", "must be claude or codex"), ("codex", "codex", "two different"),
                                ("x", "claude", "--lead takes")):
        with pytest.raises(ProjectError, match=match):
            new_project(home, f"Bad {lead} {critic}", lead=lead, critic=critic)


def test_wr_new_takes_seats(run_wr, project_dir):
    r = run_wr("new", "Seats", "--lead", "codex", "--critic", "claude")
    assert r.code == 0, r.err
    assert 'lead_agent = "codex"' in (project_dir.parent / "seats" / "project.toml").read_text()


# --- the room with other seats -----------------------------------------------------------------

def test_a_room_led_by_codex(codex_room, fake_agents):
    path = discussion.run_session(codex_room, "Codex leads", 2)
    text = path.read_text()
    assert session.turns(text) == [("Codex", 1), ("Claude", 1), ("Codex", 2), ("Claude", 2)]
    assert "opened by codex" in text and "## Synthesis" in text
    calls = fake_agents.calls()
    # four turns, then the lead sums up (then the Turkish translation, by the translator: Claude)
    assert [c["bin"] for c in calls][:5] == ["codex", "claude", "codex", "claude", "codex"]
    assert "You are Codex, the Lead Writer & Bible Editor" in calls[0]["argv"][-1]
    assert "the latest turn from Claude" in calls[0]["argv"][-1]
    assert "You are Claude, the Critic & Systems Designer" in calls[1]["argv"][1]
    assert "fair to both Codex and Claude" in calls[4]["argv"][-1]
    assert all(_arg(c["argv"], "--sandbox") == "read-only" for c in calls if c["bin"] == "codex")


def test_critic_first_and_resume_alternate(codex_room, fake_agents):
    path = discussion.run_session(codex_room, "Critic opens", 1, critic_first=True)
    assert session.turns(path.read_text()) == [("Claude", 1), ("Codex", 1)]
    discussion.resume_session(codex_room, path, 1)
    assert session.turns(path.read_text())[-2:] == [("Claude", 2), ("Codex", 2)]  # Codex spoke last


def test_resume_a_session_from_before_the_seats_changed(codex_room, project_dir, fake_agents):
    # the sample session is Claude/Gemini; Gemini spoke last. Now Codex leads: the lead opens.
    discussion.resume_session(codex_room, project_dir / "discussion" / SESSION, 1)
    assert session.turns((project_dir / "discussion" / SESSION).read_text())[-2:] == [("Codex", 6), ("Claude", 6)]


def test_bible_update_and_review_follow_the_seats(codex_room, fake_agents):
    review = bible.update_bible(codex_room)
    calls = fake_agents.calls()
    assert [c["bin"] for c in calls][:2] == ["codex", "claude"]
    assert _arg(calls[0]["argv"], "--sandbox") == "workspace-write"
    assert _arg(calls[1]["argv"], "--allowedTools") == "Read,Glob,Grep"  # the critic only reads
    assert session.turns(review.read_text()) == [("Claude", 1)]
    bible.ask(codex_room, "Is this a game?")
    assert fake_agents.calls()[-1]["bin"] == "claude"


def test_translator_can_be_codex(config, project_dir, fake_agents):
    from wroom import translate
    translate.translate_session(replace(config, translator="codex"), project_dir / "discussion" / SESSION,
                                config.language("tr"), fresh=True)
    assert [c["bin"] for c in fake_agents.calls()] == ["codex"]


def test_codex_turns_are_read_aloud_by_name():
    assert speech.to_speech("### Codex — round 2\nHello", "en").strip().startswith("Codex, round 2.")
    with pytest.raises(ValueError, match="Claude, Gemini, Codex"):
        session.append_turn(None, "GPT", 1, "x")
