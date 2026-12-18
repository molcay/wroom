"""`wr doctor`: the checks, with the fake agents (never the real CLIs)."""

from __future__ import annotations

import os
import re

from conftest import PROJECT
from wroom.doctor import FAIL, INFO, OK, WARN, doctor
from wroom.webui import auth


def _env(fake_agents, home, **extra) -> dict:
    env = dict(os.environ, WR_HOME=str(home), CLAUDE_BIN=str(fake_agents.claude), AGY_BIN=str(fake_agents.agy),
               CODEX_BIN="no-such-codex")
    env.update(extra)
    return env


def _checks(report, section: str) -> dict[str, tuple[str, str]]:
    return {c.what: (c.status, c.detail) for title, checks in report.sections if title == section for c in checks}


def test_a_healthy_home(fake_agents, home):
    r = doctor(_env(fake_agents, home))
    place = _checks(r, "Writers' room")
    assert place[str(home)][0] == OK
    status, detail = place[f"projects/{PROJECT}"]
    assert status == OK and "lead Claude, critic Gemini" in detail and "Turkish" in detail
    agents = _checks(r, "Agents")
    claude = next(v for k, v in agents.items() if k.startswith("Claude ("))
    assert claude == (OK, f"claude 0.0.0 (fake) · used by {PROJECT}")
    codex = next(v for k, v in agents.items() if k.startswith("Codex ("))
    assert codex[0] == INFO and "no project uses it" in codex[1]
    assert agents["sign-ins not checked"][0] == INFO
    assert _checks(r, "Web UI")["no login yet"][0] == WARN
    assert not r.failed and "warning(s)" in r.text()
    assert {tuple(c["argv"]) for c in fake_agents.calls()} == {("--version",)}, "no prompt is sent"


def test_a_missing_agent_that_a_project_uses_fails(fake_agents, home):
    r = doctor(_env(fake_agents, home, AGY_BIN="no-such-agy"))
    status, detail = _checks(r, "Agents")["Gemini (no-such-agy)"]
    assert status == FAIL and f"used by {PROJECT}" in detail and "AGY_BIN" in detail
    assert r.failed and "1 problem(s)" in r.text()


def test_live_sends_each_agent_one_prompt_from_the_project(fake_agents, home, project_dir):
    r = doctor(_env(fake_agents, home), live=True)
    agents = _checks(r, "Agents")
    assert agents["Claude answers"][0] == OK and agents["Gemini answers"][0] == OK
    calls = [c for c in fake_agents.calls() if c["argv"] != ["--version"]]
    assert sorted(c["bin"] for c in calls) == ["claude", "gemini"]
    assert all(os.path.realpath(c["cwd"]) == os.path.realpath(project_dir) for c in calls)
    claude = next(c for c in calls if c["bin"] == "claude")
    assert "--settings" in claude["argv"]  # the same command line as a real turn


def test_live_reports_an_agent_that_fails(fake_agents, home, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_EMPTY", "1")  # --version works, the prompt gets nothing back
    r = doctor(_env(fake_agents, home), live=True)
    status, detail = _checks(r, "Agents")["Claude answers"]
    assert status == FAIL and "signed in?" in detail


def test_bad_project_settings_and_newer_formats_fail(fake_agents, home, project_dir, monkeypatch):
    toml = project_dir / "project.toml"
    original = toml.read_text()
    toml.write_text(re.sub(r"^format = \d+", "format = 99", original, flags=re.M))
    r = doctor(_env(fake_agents, home))
    status, detail = _checks(r, "Writers' room")[f"projects/{PROJECT}"]
    assert status == FAIL and "newer wroom" in detail
    toml.write_text(original)
    monkeypatch.setattr("wroom.home.FORMAT", 2)  # as if this wr knew a later format
    r = doctor(_env(fake_agents, home))
    status, detail = _checks(r, "Writers' room")[f"projects/{PROJECT}/project.toml"]
    assert status == WARN and "wr upgrade" in detail
    monkeypatch.setattr("wroom.home.FORMAT", 1)
    toml.write_text(toml.read_text().replace('lead_agent = "claude"', 'lead_agent = "gemini"'))
    r = doctor(_env(fake_agents, home))
    status, detail = _checks(r, "Writers' room")[f"projects/{PROJECT}"]
    assert status == FAIL and "lead_agent" in detail


def test_the_web_ui_login(fake_agents, home):
    auth.Account.create("showrunner", "correct horse").save(home / ".webui-auth")
    assert _checks(doctor(_env(fake_agents, home)), "Web UI")["login set"][0] == OK
    (home / ".webui-auth").write_text("garbage")
    assert _checks(doctor(_env(fake_agents, home)), "Web UI")[".webui-auth is damaged"][0] == FAIL


def test_outside_a_home(fake_agents, tmp_path):
    env = dict(os.environ, CLAUDE_BIN=str(fake_agents.claude), AGY_BIN=str(fake_agents.agy))
    env.pop("WR_HOME", None)
    r = doctor(env, cwd=tmp_path / "cwd")
    assert _checks(r, "Writers' room")["no writers' room here"][0] == FAIL
    agents = _checks(r, "Agents")
    assert next(v for k, v in agents.items() if k.startswith("Claude ("))[1].endswith("no project uses it")


def test_wr_doctor_exit_code(run_wr, monkeypatch):
    monkeypatch.setenv("CODEX_BIN", "no-such-codex")
    r = run_wr("doctor")
    assert r.code == 0 and "Agents" in r.out and "✓ projects/lantern-coast" in r.out
    monkeypatch.setenv("CLAUDE_BIN", "no-such-claude")
    r = run_wr("doctor")
    assert r.code == 1 and "✗ Claude (no-such-claude)" in r.out
