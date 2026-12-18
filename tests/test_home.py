"""home.py: `wr init`, `wr new`, `wr import`, `wr projects`, and the project template."""

from __future__ import annotations

import json
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

from conftest import SAMPLE_PROJECT, SESSION
from wroom.cli import main
from wroom.config import Config, ConfigError
from wroom.home import (FORMAT, HOME_GITIGNORE, ProjectError, import_project, init_home, new_project,
                              projects)

NOW = datetime(2026, 12, 18, 9, 30)


@pytest.fixture
def empty_home(tmp_path: Path) -> Path:
    home, created = init_home(tmp_path / "room")
    assert created
    return home


def _files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


# --- wr init -----------------------------------------------------------------------------------

def test_init_makes_a_home(tmp_path):
    home, created = init_home(tmp_path / "a" / "b")
    assert created and home == (tmp_path / "a" / "b").resolve()
    assert tomllib.loads((home / "wroom.toml").read_text())["format"] == FORMAT
    assert (home / "projects").is_dir() and (home / "README.md").is_file()
    assert (home / ".gitignore").read_text().splitlines() == HOME_GITIGNORE


def test_init_twice_keeps_what_is_there(empty_home):
    (empty_home / "wroom.toml").write_text("format = 1\n# mine\n")
    (empty_home / "README.md").write_text("my readme")
    (empty_home / ".gitignore").write_text("node_modules/\n.tts/")
    home, created = init_home(empty_home)
    assert not created
    assert (home / "wroom.toml").read_text().endswith("# mine\n")
    assert (home / "README.md").read_text() == "my readme"
    lines = (home / ".gitignore").read_text().splitlines()
    assert lines[0] == "node_modules/" and lines.count(".tts/") == 1 and ".webui-auth" in lines
    before = (home / ".gitignore").read_text()
    init_home(home)
    assert (home / ".gitignore").read_text() == before  # nothing more to add


def test_init_refuses_a_file(tmp_path):
    (tmp_path / "f").write_text("x")
    with pytest.raises(ConfigError, match="not a folder"):
        init_home(tmp_path / "f")


def test_init_from_the_cli(tmp_path, capsys):
    assert main(["init", str(tmp_path / "stories")]) == 0
    assert (tmp_path / "stories" / "wroom.toml").is_file()
    assert "wr new" in capsys.readouterr().out
    assert main(["init", str(tmp_path / "stories")]) == 0
    assert "already a writers' room" in capsys.readouterr().out


# --- wr new ------------------------------------------------------------------------------------

def test_new_project_from_the_template(empty_home):
    dest = new_project(empty_home, "  The   Lantern Coast ", now=NOW)
    assert dest == empty_home / "projects" / "the-lantern-coast"
    files = _files(dest)
    for f in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "ROLES.md", "BRIEF.md", "DECISIONS.md",
              "bible/README.md", "bible/00-overview.md", "bible/10-glossary.md", "story/README.md",
              "discussion/README.md", ".claude/settings.json", ".claude/commands/ask-critic.md", "project.toml"):
        assert f in files, f
    assert not any(f.startswith("_claude") or f.startswith("glossary-") for f in files)  # English only
    meta = tomllib.loads((dest / "project.toml").read_text())
    assert (meta["format"], meta["name"], meta["created"]) == (FORMAT, "The Lantern Coast", "2026-12-18")
    assert meta["translation"] == {"languages": []}
    assert meta["roles"] == {"lead_agent": "claude", "critic_agent": "gemini",
                             "lead": "Lead Writer & Bible Editor", "critic": "Critic & Systems Designer"}
    roles = (dest / "ROLES.md").read_text()
    assert "## Claude — Lead Writer" in roles and "## Gemini — Critic" in roles and "{{" not in roles
    assert "You are working with Gemini" in (dest / ".claude" / "commands" / "ask-critic.md").read_text()
    assert (dest / "BRIEF.md").read_text().startswith("# Creative Brief: The Lantern Coast\n")
    settings = json.loads((dest / ".claude" / "settings.json").read_text())
    assert settings["claudeMdExcludes"] == ["**/room/CLAUDE.md", "**/room/CLAUDE.local.md", "**/room/.claude/CLAUDE.md"]
    assert settings["permissions"]["allow"] == ["Bash(wr ask:*)"]
    assert not list((empty_home / "projects").glob(".*.part"))


def test_template_is_blank_and_self_contained(empty_home):
    dest = new_project(empty_home, "Blank")
    for f in dest.rglob("*"):
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            for leftover in ("uv run", "src/wroom", "project-mmorpg", "{{"):
                assert leftover not in text, (f, leftover)
    decisions = (dest / "DECISIONS.md").read_text()
    assert not [line for line in decisions.splitlines() if line.startswith("- **D-")]


def test_new_project_names_and_slugs(empty_home):
    assert new_project(empty_home, "Gölge Çanı").name == "golge-cani"
    assert new_project(empty_home, 'Say "hi"', slug="hi").name == "hi"
    assert tomllib.loads((empty_home / "projects" / "hi" / "project.toml").read_text())["name"] == 'Say "hi"'
    with pytest.raises(ProjectError, match="already exists"):
        new_project(empty_home, "Gölge Çanı")
    for bad in ("Bad Slug", "-x", "../up", "x" * 51):
        with pytest.raises(ProjectError, match="folder name"):
            new_project(empty_home, "Anything", slug=bad)
    with pytest.raises(ProjectError, match="name"):
        new_project(empty_home, "   ")
    assert [p.slug for p in projects(empty_home)] == ["golge-cani", "hi"]


def test_new_project_needs_a_home(tmp_path):
    with pytest.raises(ConfigError, match="wr init"):
        new_project(tmp_path, "Story")


def test_a_new_project_runs_a_room(empty_home, fake_agents):
    from wroom.discussion import run_session
    new_project(empty_home, "Fresh")
    cfg = Config.from_env(home=empty_home)  # the only project: no --project needed
    path = run_session(cfg, "Opening", 1)
    assert path.parent == empty_home / "projects" / "fresh" / "discussion"
    assert {call["cwd"] for call in fake_agents.calls()} == {str(cfg.project_dir)}
    assert "### Claude — round 1" in path.read_text()


def test_new_project_with_translations(empty_home):
    dest = new_project(empty_home, "Bilingual", translations=["tr", "de", "tr"])
    meta = tomllib.loads((dest / "project.toml").read_text())
    assert meta["translation"]["languages"] == ["tr", "de"]
    tr = (dest / "glossary-tr.md").read_text()
    assert tr.startswith("# Turkish translation glossary") and "| English | Türkçe |" in tr
    de = (dest / "glossary-de.md").read_text()
    assert de.startswith("# German translation glossary") and "{{" not in de
    cfg = Config.from_env({}, home=empty_home, project="bilingual")
    assert [lang.name for lang in cfg.translations] == ["Turkish", "German"]


@pytest.mark.parametrize("bad, match", [("en", "written in English"), ("xx", "doesn't know the language 'xx'")])
def test_new_project_refuses_languages(empty_home, bad, match):
    with pytest.raises(ProjectError, match=match):
        new_project(empty_home, "X", translations=[bad])
    assert not (empty_home / "projects" / "x").exists()


def test_home_and_project_toml_are_valid_settings(empty_home):
    # the commented examples written by wr init / wr new must parse, and mean the defaults
    new_project(empty_home, "Plain")
    cfg = Config.from_env({}, home=empty_home)
    assert (cfg.speed, cfg.webui_port, cfg.languages, cfg.auto_audio) == (1.15, 8787, (), True)


# --- wr import ---------------------------------------------------------------------------------

def test_import_copies_and_leaves_the_source(empty_home, tmp_path):
    source = tmp_path / "old" / "project_dir"
    import shutil
    shutil.copytree(SAMPLE_PROJECT, source)
    (source / ".claude").mkdir()
    (source / ".claude" / "settings.json").write_text(json.dumps(
        {"claudeMdExcludes": ["**/project-mmorpg/CLAUDE.md"], "permissions": {"allow": ["Bash(uv run wr ask:*)"]}}))
    before = _files(source)
    dest = import_project(empty_home, source, name="Lantern Coast", now=NOW)
    assert dest.name == "lantern-coast"
    assert _files(dest) == before | {"project.toml"}
    assert (dest / "discussion" / SESSION).read_bytes() == (source / "discussion" / SESSION).read_bytes()
    assert _files(source) == before and not (source / "project.toml").exists()
    settings = json.loads((dest / ".claude" / "settings.json").read_text())
    assert settings["claudeMdExcludes"][0] == "**/room/CLAUDE.md"
    assert settings["permissions"]["allow"] == ["Bash(uv run wr ask:*)", "Bash(wr ask:*)"]
    assert projects(empty_home)[0].sessions == 1
    # the Turkish glossary and copies it already had make Turkish its translation language
    assert tomllib.loads((dest / "project.toml").read_text())["translation"]["languages"] == ["tr"]


def test_import_refusals(empty_home, tmp_path):
    with pytest.raises(ProjectError, match="no AGENTS.md"):
        import_project(empty_home, tmp_path)
    dest = new_project(empty_home, "Already")
    with pytest.raises(ProjectError, match="already a project"):
        import_project(empty_home, dest)
    (dest / "project.toml").unlink()
    with pytest.raises(ProjectError, match="inside this room's projects"):
        import_project(empty_home, dest)
    with pytest.raises(ProjectError, match="already exists"):
        import_project(empty_home, SAMPLE_PROJECT, slug="already")


# --- through the CLI ---------------------------------------------------------------------------

def test_new_import_and_projects_from_the_cli(run_wr, project_dir, tmp_path):
    r = run_wr("new", "Second Story", "--translate", "tr,de", "--translate", "fr")
    assert r.code == 0 and "wr session" in r.out and "-p second-story" in r.out
    meta = tomllib.loads((project_dir.parent / "second-story" / "project.toml").read_text())
    assert meta["translation"]["languages"] == ["tr", "de", "fr"]
    r = run_wr("import", str(SAMPLE_PROJECT), "--name", "Copy", "--slug", "copy")
    assert r.code == 0 and "projects/copy/" in r.out
    r = run_wr("projects")
    lines = r.out.splitlines()
    assert [line[2:].split()[0] for line in lines] == ["copy", "lantern-coast", "second-story"]
    assert lines[1].startswith("* lantern-coast") and "1 session(s)" in lines[1]  # WR_PROJECT=lantern-coast
    r = run_wr("new", "Second Story")
    assert r.code == 1 and "already exists" in r.err


def test_commands_need_a_project_when_there_are_several(run_wr, project_dir, monkeypatch):
    run_wr("new", "Other")
    monkeypatch.delenv("WR_PROJECT")
    r = run_wr("approve")
    assert r.code == 1 and "Which project?" in r.err and "lantern-coast, other" in r.err
    r = run_wr("approve", "-p", "nope")
    assert r.code == 1 and "No project 'nope'" in r.err
    r = run_wr("approve", "-p", "other")
    assert r.code == 1 and "No session files" in r.err  # the right project, which has no sessions


def test_outside_a_home_says_how_to_make_one(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for argv in (["projects"], ["new", "X"], ["approve"]):
        assert main(argv) == 1
        assert "wr init" in capsys.readouterr().err
