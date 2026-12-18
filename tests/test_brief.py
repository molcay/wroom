"""BRIEF.md as a form (brief.py) and project types."""

from __future__ import annotations

import pytest

from wroom import brief
from wroom.config import Config, ConfigError
from wroom.project_types import ProjectTypeError, available, project_type

GAME = project_type("game")


def test_only_the_game_type_for_now():
    assert available() == ["game"]
    with pytest.raises(ProjectTypeError, match="unknown project type"):
        project_type("novel")


def test_a_new_brief_reads_as_an_empty_form():
    text = brief.blank(GAME, "The Lantern Coast")
    assert text.startswith("# Creative Brief: The Lantern Coast\n\n> Fill this in yourself")
    assert "## One-line pitch\n*What is it, in one sentence?*\n" in text and "- Genre: TBD\n" in text
    f = brief.form(text, GAME)
    assert (f["filled"], f["total"]) == (0, len(GAME.brief))
    assert brief.apply(text, GAME, f["sections"]) == text


def test_filling_then_emptying_gives_the_blank_back():
    text = brief.blank(GAME, "X")
    f = brief.form(text, GAME)
    sections = f["sections"]
    sections[0]["value"] = "A forge-valley MMO."
    sections[2]["values"]["Genre"] = "MMO\nRPG"   # one line per field
    sections[2]["notes"] = "Maybe co-op first."
    filled = brief.apply(text, GAME, sections)
    assert "## One-line pitch\nA forge-valley MMO.\n" in filled
    assert "- Genre: MMO RPG\n" in filled and "- Target length: TBD\n\nMaybe co-op first.\n" in filled
    again = brief.form(filled, GAME)["sections"]
    assert again[2]["notes"] == "Maybe co-op first." and again[2]["values"]["Genre"] == "MMO RPG"
    sections[0]["value"], sections[2]["values"]["Genre"], sections[2]["notes"] = "", "", ""
    assert brief.apply(filled, GAME, sections) == text


def test_a_missing_section_is_added_and_headings_in_code_are_not_sections():
    text = "# Brief\n\n## One-line pitch\nIt.\n\n```\n## not a heading\n```\n"
    f = brief.form(text, GAME)
    assert f["sections"][0]["value"] == "It.\n\n```\n## not a heading\n```"
    out = brief.apply(text, GAME, [{"title": "hard rules (NON-negotiables)", "value": "None."}])
    assert out == text + "\n## Hard rules (non-negotiables)\nNone.\n"


def test_project_type_in_project_toml(home):
    p = home / "projects" / "lantern-coast" / "project.toml"
    assert 'type = "game"' in p.read_text()
    assert Config.from_env(home=home, project="lantern-coast").type.key == "game"
    p.write_text(p.read_text().replace('type = "game"', 'type = "novel"'))
    with pytest.raises(ConfigError, match="unknown project type 'novel'"):
        Config.from_env(home=home, project="lantern-coast")
    p.write_text("\n".join(line for line in p.read_text().splitlines() if not line.startswith("type")))
    assert Config.from_env(home=home, project="lantern-coast").project_type == "game"  # no type in project.toml: game


def test_wr_new_refuses_an_unknown_type(run_wr, project_dir):
    r = run_wr("new", "A Novel", "--type", "novel")
    assert r.code == 1 and "unknown project type" in r.err
    assert not (project_dir.parent / "a-novel").exists()
