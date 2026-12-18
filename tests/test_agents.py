"""agents.py: command lines, output cleanup, timeouts and errors, overrides."""

from __future__ import annotations

import json
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from wroom.agents import (AgentError, AgentTimeout, ask_claude, ask_gemini, clean_output,
                                strip_code_fence, strip_terminal_noise)
from wroom.config import Config, ConfigError


# --- output cleanup ----------------------------------------------------------------------------

def test_strips_osc_csi_and_charset_escapes():
    raw = "\x1b]0;agy title\x07\x1b[?25l\x1b[1;32mHello\x1b[0m \x1b]8;;http://x\x1b\\link\x1b(B\x1b=done"
    assert strip_terminal_noise(raw) == "Hello linkdone"


def test_strips_carriage_returns_eot_and_caret_d_at_line_start():
    raw = "^Done line\r\nsecond ^D stays\r\n^D\x04"
    assert strip_terminal_noise(raw) == "one line\nsecond ^D stays\n"


def test_strips_the_echoed_eof_and_its_backspaces():
    assert strip_terminal_noise("^D\x08\x08Hello\r\nwith ^D\x08\x08 inside") == "Hello\nwith  inside"


def test_strips_one_wrapping_code_fence():
    assert strip_code_fence("```markdown\n# Oturum: x\n\nbody\n```\n") == "# Oturum: x\n\nbody"
    assert strip_code_fence("```\nplain\n```") == "plain"


@pytest.mark.parametrize("text", [
    "Intro\n```\ncode\n```",          # fence not around the whole reply
    "```python\nx = 1",               # opened but never closed
    "Text\n```",                      # only a closing fence
])
def test_keeps_fences_that_do_not_wrap_the_reply(text):
    assert strip_code_fence(text) == text


def test_clean_output_trims_blank_lines_around():
    assert clean_output("\n\n\x1b[32mHi\x1b[0m\r\n\r\n") == "Hi"


# --- Claude command lines ----------------------------------------------------------------------

def _settings_arg(argv):
    return json.loads(argv[argv.index("--settings") + 1])


def test_claude_read_only_call(config, fake_agents):
    out = ask_claude(config, "You are Claude. It is your turn (round 2).")
    assert out.startswith("Claude fake turn for round 2.") and not out.endswith("\n")
    [call] = fake_agents.calls()
    argv = call["argv"]
    assert argv[:2] == ["-p", "You are Claude. It is your turn (round 2)."]
    assert argv[-2:] == ["--allowedTools", "Read,Glob,Grep"]
    assert "--permission-mode" not in argv and "--model" not in argv
    assert call["cwd"] == str(config.project_dir)


def test_claude_edit_call_for_the_bible(config, fake_agents):
    ask_claude(config, "Task: update the files in bible/ so they reflect DECISIONS.md.", edit=True)
    argv = fake_agents.calls()[0]["argv"]
    assert argv[-4:] == ["--allowedTools", "Read,Glob,Grep,Edit,Write", "--permission-mode", "acceptEdits"]
    assert (config.project_dir / "bible" / "CHANGELOG.md").exists()


def test_claude_model_and_developer_claude_md_excluded(config, fake_agents):
    ask_claude(replace(config, claude_model="opus"), "hello")
    argv = fake_agents.calls()[0]["argv"]
    assert argv[argv.index("--model") + 1] == "opus"
    excluded = _settings_arg(argv)["claudeMdExcludes"]
    home = config.home
    # every folder above the project: the home, and wherever the home sits
    for folder in (home / "projects", home, home.parent, Path("/")):
        for f in (folder / "CLAUDE.md", folder / "CLAUDE.local.md", folder / ".claude" / "CLAUDE.md"):
            assert str(f) in excluded, f
    assert str(config.project_dir / "CLAUDE.md") not in excluded  # the room's own rules still load
    assert str(Path.home() / ".claude" / "CLAUDE.md") not in excluded  # the user's own memory is theirs


# --- Gemini through agy ------------------------------------------------------------------------

def test_gemini_auto_uses_a_pty_and_cleans_the_noise(config, fake_agents):
    out = ask_gemini(config, "You are Gemini. It is your turn (round 3).")
    assert out.startswith("Gemini fake turn for round 3.")
    assert "\x1b" not in out and "\r" not in out and "^D" not in out and "\x04" not in out
    assert out.endswith("Does Gemini's round 3 idea fit the brief?")
    [call] = fake_agents.calls()
    assert call["tty"] is True and call["cwd"] == str(config.project_dir)
    assert call["argv"] == ["-p", "You are Gemini. It is your turn (round 3)."]


def test_gemini_model(config, fake_agents):
    ask_gemini(replace(config, gemini_model="gemini-3-pro"), "hi")
    assert fake_agents.calls()[0]["argv"][-2:] == ["--model", "gemini-3-pro"]


def test_gemini_plain_mode_hits_the_known_bug_with_a_helpful_error(config, fake_agents):
    with pytest.raises(AgentError, match="(?s)Gemini returned nothing.*GEMINI_MODE=bridge"):
        ask_gemini(replace(config, gemini_mode="plain"), "hi")
    assert fake_agents.calls()[0]["tty"] is False


def test_gemini_plain_mode_works_once_agy_is_fixed(config, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_TTY_BUG", "0")
    assert "Gemini fake turn" in ask_gemini(replace(config, gemini_mode="plain"), "hi")


def test_gemini_auto_falls_back_to_plain(config, fake_agents, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_AGY_PTY_EMPTY", "1")
    monkeypatch.setenv("FAKE_AGY_TTY_BUG", "0")
    assert "Gemini fake turn" in ask_gemini(config, "hi")
    assert [c["tty"] for c in fake_agents.calls()] == [True, False]
    assert "retrying with plain agy -p" in capsys.readouterr().err


def _bridge(tmp_path, reply="Bridge says hi"):
    b = tmp_path / "agy-bridge"
    b.write_text(f'#!/bin/sh\nprintf "%s" "$1" > "{tmp_path}/bridge-prompt"\necho "{reply}"\n')
    b.chmod(b.stat().st_mode | stat.S_IEXEC)
    return b


def test_gemini_auto_falls_back_to_the_bridge_last(config, fake_agents, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_AGY_PTY_EMPTY", "1")  # and plain is silent because of the bug
    cfg = replace(config, agy_bridge_bin=str(_bridge(tmp_path)))
    assert ask_gemini(cfg, "the prompt") == "Bridge says hi"
    assert (tmp_path / "bridge-prompt").read_text() == "the prompt"


def test_gemini_bridge_mode(config, fake_agents, tmp_path):
    cfg = replace(config, gemini_mode="bridge", agy_bridge_bin=str(_bridge(tmp_path)))
    assert ask_gemini(cfg, "q") == "Bridge says hi"
    assert fake_agents.calls() == []  # agy itself is not called


def test_gemini_auto_with_nothing_anywhere_is_an_error(config, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_PTY_EMPTY", "1")
    cfg = replace(config, agy_bridge_bin="no-such-agy-bridge")
    with pytest.raises(AgentError, match="Gemini returned nothing"):
        ask_gemini(cfg, "hi")


# --- errors and timeouts -----------------------------------------------------------------------

def test_failed_agent_is_an_error(config, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FAIL", "claude")
    with pytest.raises(AgentError, match="claude failed"):
        ask_claude(config, "hi")


def test_empty_claude_reply_is_an_error(config, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_EMPTY", "1")
    with pytest.raises(AgentError, match="Claude returned nothing"):
        ask_claude(config, "hi")


def test_missing_binary_is_an_error(config):
    with pytest.raises(AgentError, match="'no-such-claude' not found.*CLAUDE_BIN"):
        ask_claude(replace(config, claude_bin="no-such-claude"), "hi")
    with pytest.raises(AgentError, match="'no-such-agy' not found.*AGY_BIN"):
        ask_gemini(replace(config, agy_bin="no-such-agy"), "hi")


@pytest.mark.parametrize("ask", [ask_claude, ask_gemini])
def test_timeouts(config, fake_agents, monkeypatch, ask):
    monkeypatch.setenv("FAKE_AGENT_SLEEP", "5")
    with pytest.raises(AgentTimeout, match="did not answer within 1 s"):
        ask(replace(config, agent_timeout=1.0), "hi")
    assert len(fake_agents.calls()) == 1  # a timeout is not retried another way


# --- settings from the environment -------------------------------------------------------------

def _home(tmp_path, *projects):
    from wroom.home import init_home, new_project
    home, _ = init_home(tmp_path / "home")
    for name in projects:
        new_project(home, name)
    return home


def test_config_from_env(tmp_path):
    home = _home(tmp_path, "Only one")
    cfg = Config.from_env({"CLAUDE_BIN": "/x/claude", "AGY_BIN": "/x/agy", "CLAUDE_MODEL": "opus",
                           "GEMINI_MODE": "pty", "AGENT_TIMEOUT": "30", "AUTO_AUDIO": "0",
                           "SPEED": "1.3", "WEBUI_PORT": "9000"}, home=home)
    assert (cfg.claude_bin, cfg.agy_bin, cfg.claude_model) == ("/x/claude", "/x/agy", "opus")
    assert cfg.gemini_mode == "pty"
    assert (cfg.agent_timeout, cfg.auto_audio, cfg.auto_translate) == (30.0, False, True)
    assert (cfg.speed, cfg.webui_port) == (1.3, 9000)
    assert cfg.project_dir == home / "projects" / "only-one"  # the only project needs no --project


def test_config_defaults(tmp_path):
    cfg = Config.from_env({}, home=_home(tmp_path))
    assert (cfg.claude_bin, cfg.agy_bin, cfg.gemini_mode, cfg.agent_timeout) == ("claude", "agy", "auto", 600.0)
    assert (cfg.voice("edge", "en"), cfg.voice("edge", "tr")) == ("en-US-AvaNeural", "tr-TR-EmelNeural")
    assert (cfg.voice("piper", "en"), cfg.voice("piper", "tr")) == ("en_US-lessac-medium", "tr_TR-dfki-medium")
    assert cfg.languages == () and (cfg.lead_role, cfg.critic_role) == ("Lead Writer & Bible Editor",
                                                                         "Critic & Systems Designer")


@pytest.mark.parametrize("env", [{"GEMINI_MODE": "magic"}, {"TRANSLATOR": "gpt"}, {"SPEED": "fast"}])
def test_config_rejects_bad_values(tmp_path, env):
    with pytest.raises(ConfigError):
        Config.from_env(env, home=_home(tmp_path))


def test_find_home(project_dir):
    from wroom.config import find_home
    home = project_dir.parent.parent
    assert find_home({}, cwd=project_dir / "bible") == home       # walks up from inside a project
    assert find_home({"WR_HOME": str(home)}, cwd=Path("/")) == home
    with pytest.raises(ConfigError, match="is not a writers' room"):
        find_home({"WR_HOME": str(project_dir)})
    with pytest.raises(ConfigError, match="wr init"):
        find_home({}, cwd=home.parent)                          # no source-checkout fallback


def test_which_project(tmp_path):
    home = _home(tmp_path, "One", "Two")
    cfg = Config.from_env({}, home=home)
    assert cfg.project is None
    with pytest.raises(ConfigError, match="Which project.*one, two"):
        cfg.project_dir
    assert Config.from_env({}, home=home, project="two").project == "two"                  # --project
    assert Config.from_env({"WR_PROJECT": "one"}, home=home).project == "one"               # WR_PROJECT
    assert Config.from_env({"WR_PROJECT": "one"}, home=home, project="two").project == "two"
    assert Config.from_env({}, home=home, cwd=home / "projects" / "two" / "bible").project == "two"
    with pytest.raises(ConfigError, match="No project 'three'"):
        Config.from_env({}, home=home, project="three")
    with pytest.raises(ConfigError, match="no projects yet"):
        Config.from_env({}, home=_home(tmp_path / "empty")).project_dir
