"""The dashboard (`wr next`, GET …/dashboard): where a project stands and the next step."""

from __future__ import annotations

import os
import time

from conftest import SESSION
from wroom import dashboard, questions
from wroom.decisions import lock_decision
from wroom.home import new_project


def _kinds(d):
    return [s["kind"] for s in d["steps"]]


def test_covers_by_shared_words():
    assert dashboard.covers("Core premise and central conflict", "Core premise & central conflict")
    assert dashboard.covers("Factions & the antagonist", "Factions & antagonist")
    assert not dashboard.covers("World building", "Protagonist: want, need, flaw, arc")


def test_a_new_project_starts_with_the_brief_then_the_first_topic(home):
    from wroom.config import Config
    new_project(home, "Fresh")
    d = dashboard.dashboard(Config.from_env(home=home, project="fresh"))
    assert _kinds(d) == ["brief", "topic"]
    assert d["steps"][1]["topic"] == "Core premise & central conflict"
    assert "next in the topic plan" in d["steps"][1]["text"]
    assert (d["brief"]["filled"], d["sessions"], d["decisions"], d["questions"]) == (0, 0, 0, 0)
    assert len(d["plan"]) == 9 and not any(t["sessions"] for t in d["plan"])


def test_the_sample_project(config):
    d = dashboard.dashboard(config)
    assert _kinds(d) == ["proposals", "questions", "topic"]  # brief 7/9 is enough; no decisions yet
    assert d["pending"]["file"] == SESSION and d["steps"][0]["file"] == SESSION
    assert d["plan"][0]["sessions"] == [SESSION]
    topic = d["steps"][-1]
    assert "the last session suggested it" in topic["text"] and not topic["topic"].endswith(".")


def test_steps_go_away_as_they_are_done(config):
    for p in dashboard.dashboard(config)["pending"]["proposals"]:
        lock_decision(config, p, SESSION)
    for q in questions.read_questions(config):
        questions.dismiss_question(config, q.id)
    d = dashboard.dashboard(config)
    assert _kinds(d) == ["bible", "topic"] and d["pending"]["proposals"] == []
    later = time.time() + 5
    os.utime(config.project_dir / "bible" / "CHANGELOG.md" if (config.project_dir / "bible" / "CHANGELOG.md").exists()
             else next((config.project_dir / "bible").glob("*.md")), (later, later))
    assert _kinds(dashboard.dashboard(config)) == ["topic"]


def test_wr_next(run_wr):
    r = run_wr("next")
    assert r.code == 0
    lines = r.out.splitlines()
    assert lines[0].startswith("Next: Lock or skip") and lines[1].strip() == "→ wr approve"
    assert "  [x] Core premise & central conflict" in r.out and "  [ ] World & its rules" in r.out


def test_prompts_name_the_project_type(config):
    from wroom import bible, discussion
    assert "writers' room for this game," in discussion.turn_prompt(config, "Claude", 1, "discussion/x.md", "t")
    assert "for this game (" in bible.update_prompt(config)
