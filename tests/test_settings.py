"""Settings in wroom.toml and project.toml, and languages other than Turkish."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from conftest import SESSION
from wroom import discussion, session, speech, translate, tts_setup
from wroom.bible import ask_prompt, review_prompt, update_prompt
from wroom.config import Config, ConfigError
from wroom.home import init_home, new_project


@pytest.fixture
def room_home(tmp_path: Path) -> Path:
    home, _ = init_home(tmp_path / "home")
    new_project(home, "Story")
    return home


def write(home: Path, home_toml: str = "", project_toml: str = "") -> None:
    if home_toml:
        (home / "wroom.toml").write_text("format = 1\n" + home_toml)
    if project_toml:
        (home / "projects" / "story" / "project.toml").write_text('format = 1\nname = "Story"\n' + project_toml)


def cfg_for(home: Path, env: dict | None = None) -> Config:
    return Config.from_env(env or {}, home=home, project="story")


# --- layers ------------------------------------------------------------------------------------

def test_layers_defaults_home_project_env(room_home):
    write(room_home,
          home_toml='[agents]\nclaude_model = "opus"\ntimeout = 30\n[audio]\nspeed = 1.2\nengine = "edge"\n'
                    '[webui]\nport = 9000\n',
          project_toml='[agents]\ntimeout = 45\n[audio]\nspeed = 1.4\n')
    cfg = cfg_for(room_home)
    assert cfg.claude_model == "opus"                  # from the home
    assert (cfg.agent_timeout, cfg.speed) == (45, 1.4)  # the project overrides the home
    assert (cfg.tts_engine, cfg.webui_port) == ("edge", 9000)
    assert cfg.gemini_model == "" and cfg.auto_audio   # defaults
    cfg = cfg_for(room_home, {"SPEED": "1.3", "AGENT_TIMEOUT": "60", "WEBUI_PORT": "9100"})
    assert (cfg.speed, cfg.agent_timeout, cfg.webui_port) == (1.3, 60.0, 9100)  # the environment wins


def test_home_settings_apply_without_a_project(room_home):
    new_project(room_home, "Other")
    write(room_home, home_toml='[audio]\nauto = false\n')
    cfg = Config.from_env({}, home=room_home)
    assert cfg.project is None and cfg.auto_audio is False


def test_roles_reach_every_prompt(room_home):
    write(room_home, project_toml='[roles]\nlead = "Head Novelist"\ncritic = "Story Editor"\n')
    cfg = cfg_for(room_home)
    assert "You are Claude, the Head Novelist (see ROLES.md)" in discussion.turn_prompt(cfg, "Claude", 1, "x.md", "t")
    assert "You are Gemini, the Story Editor (see ROLES.md)" in discussion.turn_prompt(cfg, "Gemini", 1, "x.md", "t")
    assert update_prompt(cfg).startswith("You are Claude, Head Novelist for")
    assert review_prompt(cfg).startswith("You are Gemini, Story Editor for")
    assert ask_prompt(cfg, "q").startswith("You are Gemini, Story Editor for")


def test_default_roles_keep_the_prompts_as_they_were(config):
    p = discussion.turn_prompt(config, "Claude", 2, "discussion/x.md", "t")
    assert "You are Claude, the Lead Writer & Bible Editor (see ROLES.md). It is your turn (round 2)." in p
    p = discussion.turn_prompt(config, "Gemini", 2, "discussion/x.md", "t")
    assert "You are Gemini, the Critic & Systems Designer (see ROLES.md). It is your turn (round 2)." in p


@pytest.mark.parametrize("project_toml, match", [
    ('[audio]\nsped = 1.2\n', "unknown setting 'sped' in \\[audio\\]"),
    ('[sound]\nspeed = 1.2\n', "unknown setting 'sound'"),
    ('[webui]\nport = 9000\n', "unknown setting 'webui'"),          # the web UI is set for the whole room
    ('[audio]\nspeed = "fast"\n', "speed must be a number"),
    ('[audio]\nspeed = 0\n', "speed must be a number"),
    ('[audio]\nauto = "no"\n', "auto must be true or false"),
    ('[translation]\nlanguages = "tr"\n', "languages must be a list"),
    ('[translation]\nlanguages = ["en"]\n', "written in English already"),
    ('[translation]\nlanguages = ["xx"]\n', "doesn't know the language 'xx'"),
    ('[translation]\nlanguages = ["Turkish"]\n', "not a language code"),
    ('[audio.voices.tr]\nmicrosoft = "x"\n', "voices must be"),
    ('[agents]\ngemini_mode = "magic"\n', "gemini_mode must be auto, pty, plain or bridge"),
    ('[translation]\ntranslator = "gpt"\n', "translator must be claude, gemini or codex"),
    ('[audio\n', "can't be read"),
])
def test_bad_settings_are_refused_with_the_file_named(room_home, project_toml, match):
    write(room_home, project_toml=project_toml)
    with pytest.raises(ConfigError, match=match) as e:
        cfg_for(room_home)
    assert "story/project.toml" in str(e.value) or "[translation] languages" in str(e.value) \
        or "must be" in str(e.value)  # the setting can be found from the message


def test_bad_environment_values(room_home):
    for env, match in (({"SPEED": "fast"}, "SPEED must be a number"), ({"WEBUI_PORT": "x"}, "WEBUI_PORT"),
                       ({"TTS_ENGINE": "say"}, "TTS_ENGINE")):
        with pytest.raises(ConfigError, match=match):
            cfg_for(room_home, env)


# --- languages and voices ----------------------------------------------------------------------

def test_voices_from_settings_and_environment(room_home):
    write(room_home, home_toml='[audio.voices.tr]\nedge = "tr-TR-AhmetNeural"\n',
          project_toml='[translation]\nlanguages = ["tr", "de"]\n[audio.voices.tr]\npiper = "tr_TR-fahrettin-medium"\n')
    cfg = cfg_for(room_home)
    assert cfg.voice("edge", "tr") == "tr-TR-AhmetNeural"           # home
    assert cfg.voice("piper", "tr") == "tr_TR-fahrettin-medium"     # project, merged with the home's table
    assert cfg.voice("edge", "de") == "de-DE-KatjaNeural"           # built in
    assert cfg_for(room_home, {"EDGE_VOICE_TR": "tr-TR-EmelNeural"}).voice("edge", "tr") == "tr-TR-EmelNeural"


def test_a_language_wroom_doesnt_know(room_home):
    write(room_home, project_toml='[translation]\nlanguages = ["tlh"]\n[translation.names]\ntlh = "Klingon"\n'
                                  '[audio.voices.tlh]\nedge = "tlh-voice"\n')
    cfg = cfg_for(room_home)
    [lang] = cfg.translations
    assert (lang.code, lang.name) == ("tlh", "Klingon")
    assert cfg.voice("edge", "tlh") == "tlh-voice"
    with pytest.raises(ConfigError, match=r"No piper voice for Klingon.*\[audio.voices.tlh\] piper"):
        cfg.voice("piper", "tlh")
    assert "Klingon" in translate.translate_prompt("discussion/x.md", lang)


def test_generic_prompt_keeps_the_synthesis_heading(config):
    p = translate.translate_prompt("discussion/x.md", config.language("de"))
    assert p.startswith("Read the file discussion/x.md (in the folder you are running in) and translate ALL of it "
                        "into natural, fluent German.")
    assert "Keep the heading '## Synthesis' exactly as it is" in p and "glossary-de.md" in p
    assert "Özet" not in p and "Turkish" not in p


@pytest.fixture
def german(config, project_dir):
    """The sample project, translating into Turkish and German."""
    toml = project_dir / "project.toml"
    toml.write_text(toml.read_text().replace('languages = ["tr"]', 'languages = ["tr", "de"]'))
    return Config.from_env(home=project_dir.parent.parent, project="lantern-coast")


def test_wr_translate_every_language_or_one(run_wr, german, project_dir, fake_agents):
    r = run_wr("translate", SESSION)
    assert r.code == 0, r.err
    de = project_dir / "discussion" / SESSION.replace(".md", ".de.md")
    assert "Saved: discussion/" + de.name in r.out and de.read_text().startswith("# Session (German):")
    assert "## Synthesis" in de.read_text()
    assert len(fake_agents.calls()) == 1  # the sample's Turkish copy is up to date
    r = run_wr("translate", "--lang", "de", SESSION)
    assert r.code == 0 and len(fake_agents.calls()) == 1  # so is the German one now
    r = run_wr("translate", "--lang", "de", "--fresh", SESSION)
    assert r.code == 0 and len(fake_agents.calls()) == 2
    r = run_wr("translate", "--lang", "fr", SESSION)
    assert r.code == 1 and "doesn't translate into 'fr'" in r.err


def test_wr_translate_without_languages(run_wr, project_dir):
    toml = project_dir / "project.toml"
    toml.write_text(toml.read_text().replace('languages = ["tr"]', "languages = []"))
    r = run_wr("translate", SESSION)
    assert r.code == 1 and "no translation languages" in r.err


def test_post_session_and_audio_cover_every_language(german, fake_agents, fake_speech):
    path = session.create_session(german.discussion, "Fresh", 1, "claude")
    session.append_turn(path, "Claude", 1, "A turn.")
    session.append_synthesis(path, "**Summary:** short.\n- PROPOSED: x")
    discussion.post_session(replace(german, auto_translate=True, auto_audio=True), path)
    assert session.translation_path(path, "de").exists() and session.translation_path(path, "tr").exists()
    langs = [c["lang"] for c in fake_speech.calls]
    assert langs == ["en"] * 3 + ["tr"] * 3 + ["de"] * 3  # opening, turn, synthesis in each
    de_summary = fake_speech.calls[6]["text"]  # each language's synthesis is recorded first
    assert "Synthesis." in de_summary and "Proposal:" in de_summary  # German has no spoken words of its own


def test_listen_lang_choices(run_wr, german, fake_speech):
    assert run_wr("listen", "--lang", "de", "--summary", SESSION).code == 0
    assert {c["lang"] for c in fake_speech.calls} == {"de"}
    r = run_wr("listen", "--lang", "fr", SESSION)
    assert r.code == 1 and "--lang must be all or one of: en, tr, de" in r.err
    assert speech.audio_languages(german, "all") == ("en", "tr", "de")


def test_web_ui_session_lists_every_language(german, tmp_path):
    from wroom.webui.server import ProjectView
    de = german.discussion / SESSION.replace(".md", ".de.md")
    de.write_text("# Sitzung\n\n## Synthesis\n\n- PROPOSED: ein Vorschlag\n")
    ui = ProjectView(german)
    [s] = ui.session_files()
    assert s["translations"] == ["tr", "de"]
    d = ui.session_detail(german.discussion / SESSION)
    assert set(d["translations"]) == {"tr", "de"} and d["synthesis"]["de"]["proposals"] == ["ein Vorschlag"]
    assert ui.info()["languages"] == [{"code": "tr", "name": "Turkish"}, {"code": "de", "name": "German"}]


def test_setup_tts_picks_the_projects_voices(german, monkeypatch):
    got = []
    monkeypatch.setattr(tts_setup, "download_voice", lambda cfg, v: got.append(v) or True)
    tts_setup.setup_tts(german, check=False)
    assert got == ["en_US-lessac-medium", "tr_TR-dfki-medium", "de_DE-thorsten-medium"]
