"""Optional git commits ([git] commit): only the project's folder, never anything else staged."""

from __future__ import annotations

import subprocess
from dataclasses import replace

import pytest

from conftest import PROJECT
from wroom.config import Config, ConfigError
from wroom.gitcommit import commit


@pytest.fixture
def repo(home, monkeypatch):
    """The temp home as a git repository with everything committed, and a git identity of its own."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")  # not the developer's settings (signing, hooks…)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for k, v in {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                 "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.invalid"}.items():
        monkeypatch.setenv(k, v)
    git(home, "init", "-q", "-b", "main")
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "start")
    return home


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def log(home) -> list[str]:
    return git(home, "log", "--format=%s").splitlines()


def test_off_by_default_and_by_level(config, repo):
    assert config.git_commit == "off"
    (config.project_dir / "BRIEF.md").write_text("changed")
    assert commit(config, "session", "x") is None
    assert commit(replace(config, git_commit="session"), "decision", "x") is None
    assert log(repo) == ["start"]


def test_commits_only_the_project(config, repo):
    cfg = replace(config, git_commit="decision")
    (cfg.project_dir / "BRIEF.md").write_text("changed")
    (cfg.project_dir / "story" / "new.md").write_text("new file")
    (repo / "README.md").write_text("the user's own edit, staged")
    git(repo, "add", "README.md")
    note = commit(cfg, "decision", "brief saved")
    assert note == f"git: committed “{PROJECT}: brief saved”"
    assert log(repo) == [f"{PROJECT}: brief saved", "start"]
    changed = git(repo, "show", "--name-only", "--format=").split()
    assert sorted(changed) == [f"projects/{PROJECT}/BRIEF.md", f"projects/{PROJECT}/story/new.md"]
    assert git(repo, "diff", "--cached", "--name-only").split() == ["README.md"]  # still staged, not committed
    assert commit(cfg, "session", "again") is None  # nothing left to commit


def test_audio_stays_out(config, repo):
    cfg = replace(config, git_commit="session")
    cfg.audio.mkdir(parents=True, exist_ok=True)
    (cfg.audio / "x.mp3").write_bytes(b"ID3")
    assert commit(cfg, "session", "audio only") is None


def test_no_repository(config, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(config.home.parent))
    note = commit(replace(config, git_commit="session"), "session", "x")
    assert note and "not in a git repository" in note


def test_the_setting(home, monkeypatch):
    toml = home / "wroom.toml"
    toml.write_text(toml.read_text() + '\n[git]\ncommit = "session"\n')
    assert Config.from_env(home=home, project=PROJECT).git_commit == "session"
    monkeypatch.setenv("WR_GIT_COMMIT", "decision")
    assert Config.from_env(home=home, project=PROJECT).git_commit == "decision"
    monkeypatch.setenv("WR_GIT_COMMIT", "always")
    with pytest.raises(ConfigError, match="commit"):
        Config.from_env(home=home, project=PROJECT)


def test_wr_commands_commit(run_wr, repo, monkeypatch):
    monkeypatch.setenv("WR_GIT_COMMIT", "decision")
    r = run_wr("session", "Factions", "1")
    assert r.code == 0 and "git: committed" in r.err
    assert log(repo)[0].startswith(f"{PROJECT}: session ") and log(repo)[0].endswith("-factions")
    r = run_wr("questions", "dismiss", "1")
    assert r.code == 0 and log(repo)[0] == f"{PROJECT}: question 1 dismissed"
    r = run_wr("decisions")  # listing changes nothing and commits nothing
    assert r.code == 0 and "git" not in r.err
    monkeypatch.setenv("WR_GIT_COMMIT", "session")
    r = run_wr("questions", "dismiss", "2")
    assert r.code == 0 and log(repo)[0] == f"{PROJECT}: question 1 dismissed"
