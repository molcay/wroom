"""Formats and `wr upgrade`. The first release is format 1 and has no steps yet, so these tests
pretend this wr knows a format 2 (with a made-up step) to exercise the mechanism."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from conftest import PROJECT
from wroom import upgrade as up
from wroom.config import Config, ConfigError
from wroom.home import FORMAT


def test_this_release_is_format_one_with_no_steps(home):
    assert FORMAT == 1 and up.HOME_STEPS == {} and up.PROJECT_STEPS == {}
    assert up.outdated(home) == [] and up.upgrade(home) == []


@pytest.fixture
def format_two(monkeypatch):
    """This wr pretends to know format 2: the home step adds a line to .gitignore, the project
    step adds a key to project.toml."""
    def home_step(home: Path) -> list[str]:
        with open(home / ".gitignore", "a") as f:
            f.write("new-thing/\n")
        return [".gitignore: added new-thing/"]

    def project_step(project: Path) -> list[str]:
        toml = project / "project.toml"
        toml.write_text(toml.read_text().replace('name = "', 'step = true\nname = "', 1))
        return ["project.toml: step = true"]

    monkeypatch.setattr("wroom.home.FORMAT", 2)
    monkeypatch.setattr(up, "HOME_STEPS", {1: home_step})
    monkeypatch.setattr(up, "PROJECT_STEPS", {1: project_step})


def test_upgrade_steps_up_and_keeps_the_rest(home, project_dir, format_two):
    toml = project_dir / "project.toml"
    toml.write_text("# mine\n" + toml.read_text())
    assert up.outdated(home) == ["wroom.toml", f"projects/{PROJECT}"]
    assert up.upgrade(home, dry_run=True) == ["wroom.toml: format 1 → 2", f"projects/{PROJECT}: format 1 → 2"]
    assert up.read_format(home / "wroom.toml") == 1  # a dry run changes nothing

    assert up.upgrade(home) == ["wroom.toml: format 1 → 2", "  .gitignore: added new-thing/",
                                f"projects/{PROJECT}: format 1 → 2", "  project.toml: step = true"]
    assert up.read_format(home / "wroom.toml") == 2
    text = toml.read_text()
    data = tomllib.loads(text)
    assert (data["format"], data["step"], data["name"]) == (2, True, "Lantern Coast") and text.startswith("# mine\n")
    assert up.outdated(home) == [] and up.upgrade(home) == []  # a second run has nothing to do


def test_a_file_without_a_format_line_counts_as_one(home, project_dir, format_two):
    (project_dir / "project.toml").write_text('name = "Lantern Coast"\n')
    up.upgrade(home)
    data = tomllib.loads((project_dir / "project.toml").read_text())
    assert (data["format"], data["name"]) == (2, "Lantern Coast")


def test_newer_formats_are_refused(home, project_dir):
    toml = project_dir / "project.toml"
    toml.write_text(re.sub(r"^format = \d+", "format = 99", toml.read_text(), flags=re.M))
    with pytest.raises(ConfigError, match="newer wroom"):
        Config.from_env(home=home, project=PROJECT)
    with pytest.raises(ConfigError, match="newer wroom"):
        up.upgrade(home)
    (home / "wroom.toml").write_text("format = 99\n")
    with pytest.raises(ConfigError, match="newer wroom"):
        Config.from_env(home=home)


def test_older_formats_still_work_with_a_note(run_wr, format_two):
    r = run_wr("next")
    assert r.code == 0 and "run wr upgrade" in r.err
    r = run_wr("upgrade", "--dry-run")
    assert r.code == 0 and "format 1 → 2" in r.out and "without --dry-run" in r.out
    r = run_wr("upgrade")
    assert r.code == 0 and "Up to date." in r.out
    assert "upgrade" not in run_wr("next").err
    r = run_wr("upgrade")
    assert r.code == 0 and "up to date (format 2)" in r.out
