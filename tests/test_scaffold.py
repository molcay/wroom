"""The package, the `wr` entry point, the sample project and the fake agents work."""

from __future__ import annotations

import errno
import os
import shutil
import subprocess

import pytest

from conftest import SAMPLE_PROJECT, SESSION, SESSION_TR
from wroom.cli import main

COMMANDS = ["init", "new", "import", "projects", "session", "resume", "approve", "bible", "review", "ask", "translate",
            "listen", "compare-voices", "setup-tts", "webui"]


# --- CLI ---------------------------------------------------------------------------------------

def test_help_lists_every_command(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for cmd in COMMANDS:
        assert cmd in out


def test_webui_takes_host_and_port(capsys):
    # never run `main(["webui"])` here: it would really serve (a real home, if one is found)
    with pytest.raises(SystemExit):
        main(["webui", "--help"])
    out = capsys.readouterr().out
    assert "--host" in out and "--port" in out


def test_wr_console_script_is_installed():
    wr = shutil.which("wr")
    assert wr, "run the tests with `uv run pytest` so the `wr` script is on PATH"
    r = subprocess.run([wr, "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("wr ")


# --- sample project ------------------------------------------------------------------------------

def test_workspace_is_an_isolated_copy(project_dir):
    assert project_dir != SAMPLE_PROJECT
    for name in ("AGENTS.md", "BRIEF.md", "ROLES.md", "DECISIONS.md", "OPEN_QUESTIONS.md", "glossary-tr.md"):
        assert (project_dir / name).is_file(), name
    (project_dir / "DECISIONS.md").write_text("changed")
    assert (SAMPLE_PROJECT / "DECISIONS.md").read_text() != "changed"


def test_workspace_has_the_real_session(project_dir):
    en = (project_dir / "discussion" / SESSION).read_text(encoding="utf-8")
    tr = (project_dir / "discussion" / SESSION_TR).read_text(encoding="utf-8")
    assert en.startswith("# Session: Core premise and central conflict")
    assert en.count("## Synthesis") == 2 and "### Gemini — round 5" in en
    assert tr.startswith("# Oturum:") and "## Özet" in tr


def test_decisions_example_is_only_inside_a_comment(project_dir):
    lines = (project_dir / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
    assert not [l for l in lines if l.startswith("- **D-")]
    assert any("**D-001**" in l for l in lines)  # the commented-out example that must not count


# --- fake agents -------------------------------------------------------------------------------

def run_fake(path, *args, cwd):
    return subprocess.run([str(path), *args], cwd=cwd, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=30)


def run_in_pty(path, *args, cwd) -> bytes:
    """Run a command with stdout on a pseudo-terminal, as the real code must do for agy."""
    master, slave = os.openpty()
    proc = subprocess.Popen([str(path), *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=slave, stderr=slave)
    os.close(slave)
    chunks = []
    while True:
        try:
            data = os.read(master, 4096)
        except OSError as e:  # Linux raises EIO once the child closes the terminal
            if e.errno != errno.EIO:
                raise
            break
        if not data:
            break
        chunks.append(data)
    os.close(master)
    assert proc.wait(timeout=30) == 0
    return b"".join(chunks)


def test_fake_claude_turn_and_call_log(project_dir, fake_agents):
    r = run_fake(fake_agents.claude, "-p", "You are Claude. It is your turn (round 3).",
                 "--allowedTools", "Read,Glob,Grep", cwd=project_dir)
    assert r.returncode == 0
    assert "round 3" in r.stdout and "PROPOSED DECISION:" in r.stdout
    [call] = fake_agents.calls()
    assert call["bin"] == "claude" and call["cwd"] == str(project_dir.resolve())
    assert call["argv"][-2:] == ["--allowedTools", "Read,Glob,Grep"]


def test_fake_claude_synthesis(project_dir, fake_agents):
    r = run_fake(fake_agents.claude, "-p", "You are the neutral note-taker ...", cwd=project_dir)
    assert "- PROPOSED: " in r.stdout and "- QUESTION: " in r.stdout


def test_fake_claude_translation(project_dir, fake_agents, monkeypatch):
    prompt = f"Read the file discussion/{SESSION} and translate ALL of it into natural, fluent Turkish."
    r = run_fake(fake_agents.claude, "-p", prompt, cwd=project_dir)
    assert r.stdout.startswith("# Oturum: ") and "### Claude — 1. tur" in r.stdout and "## Özet" in r.stdout
    monkeypatch.setenv("FAKE_AGENT_FENCE", "1")
    assert run_fake(fake_agents.claude, "-p", prompt, cwd=project_dir).stdout.startswith("```markdown\n")


def test_fake_claude_edits_bible_only_with_edit_permissions(project_dir, fake_agents):
    prompt = "Task: update the files in bible/ so they reflect every decision."
    changelog = project_dir / "bible" / "CHANGELOG.md"
    run_fake(fake_agents.claude, "-p", prompt, "--allowedTools", "Read,Glob,Grep", cwd=project_dir)
    assert not changelog.exists()
    run_fake(fake_agents.claude, "-p", prompt, "--allowedTools", "Read,Glob,Grep,Edit,Write",
             "--permission-mode", "acceptEdits", cwd=project_dir)
    assert "Fake update" in changelog.read_text()


def test_fake_agy_is_silent_without_a_terminal(project_dir, fake_agents):
    r = run_fake(fake_agents.agy, "-p", "Your turn (round 1).", cwd=project_dir)
    assert r.returncode == 0 and r.stdout == ""


def test_fake_agy_through_a_pty_adds_terminal_noise(project_dir, fake_agents):
    out = run_in_pty(fake_agents.agy, "-p", "You are Gemini. It is your turn (round 2).", cwd=project_dir)
    assert b"Gemini fake turn for round 2" in out
    assert b"\x1b]0;agy\x07" in out and b"\x1b[32m" in out and b"\r\n" in out and b"^D" in out


def test_fake_failure_and_empty_modes(project_dir, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FAIL", "claude")
    assert run_fake(fake_agents.claude, "-p", "x", cwd=project_dir).returncode == 1
    monkeypatch.setenv("FAKE_AGENT_FAIL", "")
    monkeypatch.setenv("FAKE_AGENT_EMPTY", "1")
    r = run_fake(fake_agents.claude, "-p", "x", cwd=project_dir)
    assert r.returncode == 0 and r.stdout == ""
