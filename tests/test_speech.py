"""Speech: text preparation, speed, voices, file names, engine choice.
The engines themselves are replaced by the autouse `fake_speech` fixture."""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace

import pytest

from conftest import SESSION
from wroom import session, speech

# --- Markdown → speech text --------------------------------------------------------------------


def say(md, lang="en"):
    return speech.to_speech(md, lang).strip()


@pytest.mark.parametrize("md, expected", [
    ("Before\n```python\nx = 1\n```\nAfter", "Before\n\nAfter"),                 # code blocks
    ("A <!-- hidden\nnote --> B", "A  B"),                                        # comments
    ("^DHello", "Hello"),                                                         # stray ^D
    ("_Started 2026-12-17 · 3 rounds · opened by claude_\nText", "Text"),         # italic metadata
    ("### Claude — round 2", "Claude, round 2."),                                 # turn headings
    ("## Proposal: The Lantern Coast", "Proposal: The Lantern Coast."),               # other headings
    ("A\n\n---\n\nB", "A\n\nB"),                                                  # rules
    ("- [ ] Decide the tone\n- [x] Done", "Decide the tone\nDone"),               # checkboxes
    ("- one\n* two", "one\ntwo"),                                                 # bullets
    ("See [the bible](bible/01-world.md).", "See the bible."),                    # links
    ("Use `wr session` now", "Use wr session now"),                                     # inline code
    ("**bold** and *italic* and __under__", "bold and italic and under"),         # emphasis
    ("| a | b |\n|---|---|\n| 1 | 2 |", "a, b.\n\n1, 2."),                        # tables
    ("Glow is 0–100 here", "Glow is 0 to 100 here"),                                # ranges (en)
    ("A — b – c", "A, b, c"),                                                     # other dashes
])
def test_to_speech_rules(md, expected):
    assert say(md) == expected


def test_turkish_ranges_and_markers():
    assert say("Glow 0–100 arası", "tr") == "Glow 0 ile 100 arası"
    assert say("- PROPOSED: a\n- QUESTION: b\nPROPOSED DECISION: c\nQUESTION FOR SHOWRUNNER: d", "tr") == \
        "Öneri: a\nSoru: b\nKarar önerisi: c\nSana bir soru: d"


def test_english_markers():
    assert say("- PROPOSED: a\n- QUESTION: b\nPROPOSED DECISION: c\nQUESTION FOR SHOWRUNNER: d") == \
        "Proposal: a\nQuestion: b\nProposed decision: c\nQuestion for you: d"


def test_summary_is_the_last_synthesis(project_dir):
    md = (project_dir / "discussion" / SESSION).read_text()
    text = speech.summary_only(md)
    assert text == "## Synthesis\n" + session.last_synthesis(md) + "\n"
    assert text.count("## Synthesis") == 1 and "### Claude" not in text
    assert "Settle the tide pacing" in text  # from the second (last) synthesis, not the first


def test_summary_of_the_turkish_copy_uses_ozet(project_dir):
    md = (project_dir / "discussion" / SESSION.replace(".md", ".tr.md")).read_text()
    assert speech.summary_only(md).startswith("## Özet\n")


def test_sample_is_about_150_words_ending_at_a_sentence():
    text = " ".join(f"Sentence number {i} has exactly seven words." for i in range(60))
    sample = speech.first_words(text)
    words = len(sample.split())
    assert 150 <= words < 157 and sample.rstrip().endswith(".")


# --- speed and voices ---------------------------------------------------------------------------

@pytest.mark.parametrize("speed, rate", [(1.15, "+15%"), (1.0, "+0%"), (1.3, "+30%"), (0.9, "-10%"),
                                         (1.125, "+13%"), (0.875, "-13%")])
def test_edge_rate(speed, rate):
    assert speech.edge_rate(speed) == rate


def test_piper_length_scale():
    assert speech.piper_length_scale(1.15) == pytest.approx(0.8696, abs=1e-4)
    assert speech.piper_length_scale(1.0) == 1.0


def test_voices(config):
    assert speech.voice_for(config, "edge", "en") == "en-US-AvaNeural"
    assert speech.voice_for(config, "edge", "tr") == "tr-TR-EmelNeural"
    assert speech.voice_for(config, "piper", "en") == "en_US-lessac-medium"
    assert speech.voice_for(config, "piper", "tr") == "tr_TR-dfki-medium"
    assert speech.piper_model(config, "tr_TR-dfki-medium") == config.home / ".tts" / "piper-voices" / "tr_TR-dfki-medium.onnx"


# --- file names, engine choice, the command ----------------------------------------------------

def test_sample_names(config):
    src = config.discussion / "2026-12-17-0905-x.md"
    base = lambda *a: speech.audio_base(config, src, *a).name  # noqa: E731
    assert base("en", "edge", False) == "2026-12-17-0905-x.en.sample.edge"
    assert base("tr", "piper", True) == "2026-12-17-0905-x.tr.summary.sample.piper"


def clips(folder):
    return sorted(f.name for f in folder.glob("*.*") if f.name != speech.PLAYLIST)


def test_a_clip_per_part_with_a_playlist(config, project_dir, fake_speech, capsys):
    src = project_dir / "discussion" / SESSION
    made = speech.listen(config, src, ("en",))
    folder = speech.clip_folder(config, src, "en", "edge")
    assert folder == config.audio / SESSION.removesuffix(".md") / "en.edge"
    assert [p.name for p in made] == clips(folder) and len(made) == 13
    assert [p.name.split(".")[0] for p in made][:3] == ["01-session-core-premise-and-central-conflic",
                                                        "02-claude-round-1", "03-gemini-round-1"]
    assert re.fullmatch(r"13-synthesis\.[0-9a-f]{10}\.mp3", made[-1].name)
    listed = json.loads((folder / speech.PLAYLIST).read_text())["clips"]
    assert [c["stem"] for c in listed] == [p.name.removesuffix(".mp3") for p in made]
    assert (listed[0]["title"], listed[0]["kind"]) == ("Session: Core premise and central conflict", "opening")
    assert (listed[1]["title"], listed[1]["kind"]) == ("Claude — round 1", "Claude")
    assert fake_speech.calls[0]["text"].startswith("\nSynthesis.")  # the summary is recorded first
    assert "Settle the tide pacing" in fake_speech.calls[0]["text"]  # the last synthesis, not the first
    assert "(13 parts, 13 new)" in capsys.readouterr().out


def test_after_a_resume_only_the_new_parts_are_recorded(config, project_dir, fake_speech, capsys):
    src = project_dir / "discussion" / SESSION
    first = speech.listen(config, src, ("en",))
    session.append_continuation(src, "Shorter nights.")
    session.append_turn(src, "Claude", 6, "Six minutes.")
    session.append_synthesis(src, "**Summary:** nights are six minutes.")
    capsys.readouterr()
    fake_speech.calls.clear()
    second = speech.listen(config, src, ("en",))
    assert second[:13] == first and len(second) == 16
    synthesis, continued, turn = (c["text"] for c in fake_speech.calls)
    assert synthesis.startswith("\nSynthesis.") and "six minutes" in synthesis
    assert continued.lstrip().startswith("Continued ") and "Shorter nights." in continued
    assert turn.startswith("\nClaude, round 6.")
    assert "(16 parts, 3 new)" in capsys.readouterr().out
    fake_speech.calls.clear()
    speech.listen(config, src, ("en",))
    assert fake_speech.calls == []


def test_a_new_voice_or_speed_records_again_and_old_clips_go(config, project_dir, fake_speech):
    src = project_dir / "discussion" / SESSION
    first = speech.listen(config, src, ("en",))
    fake_speech.calls.clear()
    second = speech.listen(replace(config, speed=1.3), src, ("en",))
    assert len(fake_speech.calls) == 13 and not set(first) & set(second)
    assert clips(speech.clip_folder(config, src, "en", "edge")) == [p.name for p in second]


def test_summary_is_the_last_synthesis_clip_and_is_kept_for_later(config, project_dir, fake_speech):
    src = project_dir / "discussion" / SESSION
    [summary] = speech.listen(config, src, ("en",), summary=True)
    assert summary.name.startswith("13-synthesis.")
    fake_speech.calls.clear()
    full = speech.listen(config, src, ("en",))
    assert full[-1] == summary and len(fake_speech.calls) == 12


def test_a_renumbered_part_keeps_its_clip(config, project_dir, fake_speech):
    src = project_dir / "discussion" / SESSION
    old = speech.listen(config, src, ("en",))
    text = src.read_text()
    src.write_text(text.replace("### Claude — round 1", "### Claude — round 0\n\nA new first turn.\n\n### Claude — round 1", 1))
    fake_speech.calls.clear()
    new = speech.listen(config, src, ("en",))
    assert len(fake_speech.calls) == 1 and new[2].name.startswith("03-claude-round-1.")
    assert new[2].name.split(".")[1] == old[1].name.split(".")[1]  # renamed, not recorded again


def test_listen_both_languages(config, project_dir, fake_speech):
    src = project_dir / "discussion" / SESSION
    made = speech.listen(config, src, ("en", "tr"), "auto", summary=True)
    assert [(p.parent.name, p.name.split(".")[0]) for p in made] == [("en.edge", "13-synthesis"), ("tr.edge", "13-ozet")]
    en, tr = fake_speech.calls
    assert en["text"].startswith("\nSynthesis.") and "Proposal:" in en["text"]
    assert tr["text"].startswith("\nÖzet.") and "Öneri:" in tr["text"]


def test_listen_translates_the_new_parts_first(config, project_dir, fake_agents, fake_speech):
    src = project_dir / "discussion" / SESSION
    speech.listen(config, src, ("tr",), "auto", summary=True)
    assert fake_agents.calls() == []  # the copy is up to date
    session.append_turn(src, "Claude", 6, "Six minutes.")
    speech.listen(config, src, ("tr",), "auto")
    assert [c["bin"] for c in fake_agents.calls()] == ["claude"]
    assert "Claude, 6. tur" in fake_speech.calls[-1]["text"]


def test_auto_falls_back_to_piper_when_edge_fails(config, project_dir, fake_speech, monkeypatch):
    def offline(*a):
        raise speech.SpeechError("edge-tts failed (offline)")
    monkeypatch.setitem(speech.SYNTH, "edge", offline)
    made = speech.listen(config, project_dir / "discussion" / SESSION, ("en",), "auto", summary=True)
    assert [(p.parent.name, p.suffix) for p in made] == [("en.piper", ".m4a")]


def test_all_engines(config, project_dir, fake_speech):
    made = speech.listen(config, project_dir / "discussion" / SESSION, ("en",), "all", summary=True, sample=True)
    assert [p.name.split(".", 1)[1] for p in made] == ["en.summary.sample.edge.mp3", "en.summary.sample.piper.m4a"]
    made = speech.listen(config, project_dir / "discussion" / SESSION, ("en",), "all", summary=True)
    assert [p.parent.name for p in made] == ["en.edge", "en.piper"]


def test_starting_at(tmp_path):
    files = [tmp_path / n for n in ("01-a.x.mp3", "02-b.x.mp3", "03-c.x.mp3", "s.en.sample.edge.mp3")]
    assert [f.name for f in speech.starting_at(files, 2)] == ["02-b.x.mp3", "03-c.x.mp3", "s.en.sample.edge.mp3"]
    assert speech.starting_at(files, 1) == files


def test_engine_not_installed(config, monkeypatch):
    monkeypatch.setattr(speech, "available", lambda cfg, e: e == "edge")
    with pytest.raises(speech.SpeechError, match="piper is not installed"):
        speech.choose_engines(config, "piper")
    assert speech.choose_engines(config, "all") == ["edge"]
    monkeypatch.setattr(speech, "available", lambda cfg, e: False)
    with pytest.raises(speech.SpeechError, match="No speech engine installed"):
        speech.choose_engines(config, "auto")


def test_piper_needs_downloaded_voices(config, fake_speech):
    available = fake_speech.real_available
    assert available(config, "edge") is True
    assert available(config, "piper") is False  # the temp home has no .tts/piper-voices
    config.piper_voices.mkdir(parents=True)
    (config.piper_voices / "en_US-lessac-medium.onnx").write_bytes(b"x")
    assert available(config, "piper") is True


def test_nothing_to_read(config, project_dir):
    p = session.create_session(config.discussion, "No synthesis", 1, "claude")
    with pytest.raises(speech.SpeechError, match="Nothing to read"):
        speech.listen(config, p, ("en",), "auto", summary=True)


def test_wr_listen_and_compare_voices(run_wr, project_dir, fake_speech, monkeypatch):
    played = []
    monkeypatch.setattr(speech, "play", lambda files: played.extend(files))
    r = run_wr("listen", "--lang", "en", "--summary")
    assert r.code == 0, r.err
    assert "Saved: discussion/audio/" in r.out and played == []
    r = run_wr("listen", "--lang", "en", "--play", "--from", "12")
    assert r.code == 0, r.err
    assert [p.name[:3] for p in played] == ["12-", "13-"]
    played.clear()
    r = run_wr("compare-voices", "--lang", "tr")
    assert r.code == 0, r.err
    assert [p.name.split(".", 1)[1] for p in played] == ["tr.summary.sample.edge.mp3", "tr.summary.sample.piper.m4a"]


def test_piper_wav_becomes_m4a_only_with_afconvert(tmp_path, monkeypatch):
    wav = tmp_path / "x.en.piper.wav"
    wav.write_bytes(b"RIFF")
    monkeypatch.setattr(speech.shutil, "which", lambda name: None)
    assert speech.to_m4a(wav) == wav and wav.exists()
