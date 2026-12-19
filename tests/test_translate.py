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
                 "gods, spirits and mythic figures unchanged", "no code fences around it", "'<!-- part 3 -->'"):
        assert rule in p, rule
    assert "already translated" not in p
    p = translate.translate_prompt("w.md", KNOWN["de"], ("discussion/x.md", "discussion/x.de.md"))
    assert "continue the session discussion/x.md; its earlier parts are already translated in discussion/x.de.md" in p


def _fresh_copy(project_dir):
    """The sample session with its Turkish copy (and any kept parts) removed."""
    src = project_dir / "discussion" / SESSION
    session.translation_path(src, "tr").unlink()
    return src


def _recording_work_files(monkeypatch):
    """What each translator call was given to translate (the work file, read during the call)."""
    sent = []
    real = translate.agents.ask

    def ask(cfg, who, prompt):
        rel = prompt.split("Read the file ", 1)[1].split(" ", 1)[0]
        sent.append(((cfg.project_dir / rel).read_text(), prompt))
        return real(cfg, who, prompt)
    monkeypatch.setattr(translate.agents, "ask", ask)
    return sent


def test_translate_writes_tr_md_with_claude_read_only(config, project_dir, fake_agents):
    src = _fresh_copy(project_dir)
    out = translate.translate_session(config, src, TR)
    assert out == project_dir / "discussion" / SESSION_TR
    text = out.read_text()
    assert text.startswith("# Oturum: Core premise") and "### Gemini — 5. tur" in text and text.endswith(".\n")
    assert "<!-- part" not in text
    [call] = fake_agents.calls()  # every part in one call
    assert call["bin"] == "claude" and call["argv"][call["argv"].index("--allowedTools") + 1] == "Read,Glob,Grep"
    stem = SESSION.removesuffix(".md")
    assert f"Read the file discussion/.translated/{stem}.tr.todo.md " in call["argv"][1]
    kept = project_dir / "discussion" / ".translated"
    assert sorted(f.name for f in kept.iterdir()) == [f"{stem}.tr.json"]  # the work file is gone
    assert not list(out.parent.glob("*.part"))


def test_translator_gemini(config, project_dir, fake_agents):
    translate.translate_session(replace(config, translator="gemini"), _fresh_copy(project_dir), TR)
    assert [c["bin"] for c in fake_agents.calls()] == ["gemini"]


def test_a_wrapping_code_fence_is_removed(config, project_dir, fake_agents, monkeypatch):
    monkeypatch.setenv("FAKE_AGENT_FENCE", "1")
    out = translate.translate_session(config, _fresh_copy(project_dir), TR)
    text = out.read_text()
    assert text.startswith("# Oturum:") and "```" not in text


def test_refuses_a_translated_file(config, project_dir):
    with pytest.raises(ValueError, match="already a translated file"):
        translate.translate_session(config, project_dir / "discussion" / SESSION_TR, TR)


def test_a_copy_from_before_parts_were_kept_counts_as_translated(project_dir):
    """The sample's Turkish copy was made without kept parts: its parts line up with the English
    ones, so nothing needs translating, whatever the files' times."""
    src = project_dir / "discussion" / SESSION
    os.utime(session.translation_path(src, "tr"), (1000, 1000))  # older than the English file
    assert not translate.needs_translation(src, "tr")
    session.append_turn(src, "Claude", 6, "One more idea.")
    assert translate.needs_translation(src, "tr")
    session.translation_path(src, "tr").unlink()
    assert translate.needs_translation(src, "tr")


def test_a_resume_translates_only_the_new_parts(config, project_dir, fake_agents, monkeypatch):
    src = project_dir / "discussion" / SESSION
    before = session.split_parts(session.translation_path(src, "tr").read_text())
    session.append_continuation(src, "Shorter nights, please.")
    session.append_turn(src, "Claude", 6, "Nights of six minutes.")
    sent = _recording_work_files(monkeypatch)
    out = translate.translate_session(config, src, TR)
    [(work, prompt)] = sent
    assert work.startswith("<!-- part 14 -->\n\n---\n\n## Continued ") and "<!-- part 15 -->\n\n### Claude — round 6" in work
    assert "Gemini — round 5" not in work
    assert f"its earlier parts are already translated in discussion/{SESSION_TR}" in prompt
    after = session.split_parts(out.read_text())
    assert [p.strip() for p in after[:13]] == [p.strip() for p in before]  # word for word the same
    assert after[13].lstrip().startswith("---\n\n## Devam ") and after[14].startswith("### Claude — 6. tur")
    assert not translate.needs_translation(src, "tr")
    translate.translate_session(config, src, TR)  # up to date: no call
    assert len(fake_agents.calls()) == 1


def test_a_changed_part_is_translated_again(config, project_dir, fake_agents, monkeypatch):
    src = project_dir / "discussion" / SESSION
    translate.translate_session(config, src, TR)  # keeps the parts (no call: the copy is up to date)
    assert fake_agents.calls() == []
    src.write_text(src.read_text().replace("### Gemini — round 2\n", "### Gemini — round 2\n\nAn added line.\n"))
    sent = _recording_work_files(monkeypatch)
    translate.translate_session(config, src, TR)
    [(work, _)] = sent
    assert work.startswith("<!-- part 5 -->\n\n### Gemini — round 2\n\nAn added line.") and work.count("<!-- part") == 1


def test_hand_edits_to_the_copy_are_kept(config, project_dir, fake_agents):
    src = project_dir / "discussion" / SESSION
    copy = translate.translate_session(config, src, TR)
    copy.write_text(copy.read_text().replace("# Oturum: Core premise", "# Oturum: Temel öncül"))
    session.append_turn(src, "Claude", 6, "One more idea.")
    translate.translate_session(config, src, TR)
    text = copy.read_text()
    assert text.startswith("# Oturum: Temel öncül") and "### Claude — 6. tur" in text


def test_fresh_translates_every_part_again(config, project_dir, fake_agents, monkeypatch):
    src = project_dir / "discussion" / SESSION
    sent = _recording_work_files(monkeypatch)
    translate.translate_session(config, src, TR, fresh=True)
    [(work, _)] = sent
    assert work.count("<!-- part") == 13


def test_lost_part_markers_fall_back_to_one_call_per_part(config, fake_agents, monkeypatch):
    src = session.create_session(config.discussion, "Small", 1, "claude")
    session.append_turn(src, "Claude", 1, "A turn.")
    session.append_synthesis(src, "**Summary:** short.")
    monkeypatch.setenv("FAKE_AGENT_REPLY", "Bir çeviri.")  # no part lines at all
    out = translate.translate_session(config, src, TR)
    assert len(fake_agents.calls()) == 1 + 3
    assert out.read_text() == "Bir çeviri.\n\nBir çeviri.\n\nBir çeviri.\n"


@pytest.mark.parametrize("reply, numbers, expected", [
    ("Here it is:\n<!-- part 2 -->\n\nA\n\n<!-- part 3 -->\nB\n", [2, 3], {2: "A", 3: "B"}),  # a preface is dropped
    ("<!--part 2-->\nA\n  <!--  part 3  -->  \nB", [2, 3], {2: "A", 3: "B"}),                   # spacing varies
    ("<!-- part 2 -->\nA\nB", [2, 3], None),                                                  # a part line lost
    ("<!-- part 3 -->\nB\n<!-- part 2 -->\nA", [2, 3], None),                                 # out of order
    ("<!-- part 2 -->\n\n<!-- part 3 -->\nB", [2, 3], None),                                  # an empty part
    ("Just the text.", [7], {7: "Just the text."}),                                           # one part, no line
])
def test_split_reply(reply, numbers, expected):
    assert translate._split_reply(reply, numbers) == expected


def test_english_source():
    from pathlib import Path
    assert translate.english_source(Path("d/a.tr.md")) == Path("d/a.md")
    assert translate.english_source(Path("d/a.md")) == Path("d/a.md")


def test_wr_translate(run_wr, project_dir, fake_agents):
    r = run_wr("translate", SESSION_TR)  # the Turkish name is accepted and means its English file
    assert r.code == 0, r.err
    assert f"Saved: discussion/{SESSION_TR}" in r.out and fake_agents.calls() == []  # already up to date
    r = run_wr("translate", "--fresh", SESSION)
    assert r.code == 0 and len(fake_agents.calls()) == 1
