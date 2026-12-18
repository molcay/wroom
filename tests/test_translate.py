"""Translation."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

from conftest import SESSION, SESSION_TR
from wroom import session, translate
from wroom.languages import KNOWN

TR = KNOWN["tr"]


def test_prompt_rules():
    p = translate.translate_prompt("discussion/x.md", TR)
    assert p.startswith("Read the file discussion/x.md ")
    for rule in ("glossary-tr.md", "Section 1", "Section 2", "'## Synthesis' as '## Özet'", "'round' in headings as 'tur'",
                 "'PROPOSED:', 'QUESTION:', 'PROPOSED DECISION:', 'QUESTION FOR SHOWRUNNER:'",
                 "gods, spirits and mythic figures unchanged", "no code fences around it"):
        assert rule in p, rule


def test_translate_writes_tr_md_with_claude_read_only(config, project_dir, fake_agents):
    src = project_dir / "discussion" / SESSION
    out = translate.translate_session(config, src, TR)
    assert out == project_dir / "discussion" / SESSION_TR
    text = out.read_text()
    assert text.startswith("# Oturum: Core premise") and "### Gemini — 5. tur" in text and text.endswith(".\n")
    [call] = fake_agents.calls()
    assert call["bin"] == "claude" and call["argv"][call["argv"].index("--allowedTools") + 1] == "Read,Glob,Grep"
    assert f"Read the file discussion/{SESSION} " in call["argv"][1]
    assert not list(out.parent.glob("*.part"))


def test_translator_gemini(config, project_dir, fake_agents):
    translate.translate_session(replace(config, translator="gemini"), project_dir / "discussion" / SESSION, TR)
    assert [c["bin"] for c in fake_agents.calls()] == ["gemini"]


def test_a_wrapping_code_fence_is_removed(config, project_dir, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FENCE", "1")
    out = translate.translate_session(config, project_dir / "discussion" / SESSION, TR)
    text = out.read_text()
    assert text.startswith("# Oturum:") and "```" not in text.splitlines()[-1]


def test_refuses_a_translated_file(config, project_dir):
    with pytest.raises(ValueError, match="already a translated file"):
        translate.translate_session(config, project_dir / "discussion" / SESSION_TR, TR)


def test_needs_translation_by_age(project_dir):
    src = project_dir / "discussion" / SESSION
    tr = session.translation_path(src, "tr")
    os.utime(src, (1000, 1000))
    os.utime(tr, (2000, 2000))
    assert not translate.needs_translation(src, "tr")
    os.utime(src, (3000, 3000))  # English changed after the translation (e.g. resumed)
    assert translate.needs_translation(src, "tr")
    tr.unlink()
    assert translate.needs_translation(src, "tr")


def test_up_to_date_translation_is_kept_unless_forced(config, project_dir, fake_agents):
    src = project_dir / "discussion" / SESSION
    os.utime(src, (1000, 1000))
    before = session.translation_path(src, "tr").read_text()
    translate.translate_session(config, src, TR, force=False)
    assert fake_agents.calls() == [] and session.translation_path(src, "tr").read_text() == before
    translate.translate_session(config, src, TR)  # the command always translates
    assert len(fake_agents.calls()) == 1


def test_english_source():
    from pathlib import Path
    assert translate.english_source(Path("d/a.tr.md")) == Path("d/a.md")
    assert translate.english_source(Path("d/a.md")) == Path("d/a.md")


def test_wr_translate(run_wr, project_dir):
    r = run_wr("translate", SESSION_TR)  # the Turkish name is accepted and means its English file
    assert r.code == 0, r.err
    assert f"Saved: discussion/{SESSION_TR}" in r.out
