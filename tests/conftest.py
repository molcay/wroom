"""Shared pytest fixtures: a temp home holding a copy of the sample project, and fake agent CLIs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from wroom.config import Config

TESTS = Path(__file__).parent
FAKES = TESTS / "fakes"
SAMPLE_PROJECT = TESTS / "data" / "lantern-coast"  # the sample project (an invented session), imported into each test's home
PROJECT = "lantern-coast"

# The real session used as a fixture: 5 rounds (resumed once), two syntheses, with a Turkish copy.
SESSION = "2026-12-16-1415-core-premise-and-central-conflict.md"
SESSION_TR = "2026-12-16-1415-core-premise-and-central-conflict.tr.md"

# Settings that would make a test depend on the developer's shell.
_ENV_TO_CLEAR = (
    "CLAUDE_MODEL", "GEMINI_MODEL", "CODEX_MODEL", "GEMINI_MODE", "TRANSLATOR", "SPEED", "TTS_ENGINE",
    "EDGE_VOICE_EN", "EDGE_VOICE_TR", "PIPER_VOICE_EN", "PIPER_VOICE_TR",
    "FAKE_AGENT_REPLY", "FAKE_AGENT_FAIL", "FAKE_AGENT_FENCE", "FAKE_AGENT_EMPTY", "FAKE_AGY_TTY_BUG",
    "FAKE_AGY_PTY_EMPTY", "FAKE_AGENT_SLEEP", "AGENT_TIMEOUT",
    "AUTO_TRANSLATE",
)


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test may touch the real repo or reach the real `claude` / `agy`.
    Tests run from a temp folder (so relative paths can't hit a real room), and the
    agents point at names that don't exist until the `fake_agents` fixture sets the fakes."""
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("WR_HOME", raising=False)
    monkeypatch.delenv("WR_PROJECT", raising=False)
    monkeypatch.setenv("AUTO_AUDIO", "0")
    monkeypatch.setenv("CLAUDE_BIN", "real-claude-is-not-allowed-in-tests")
    monkeypatch.setenv("AGY_BIN", "real-agy-is-not-allowed-in-tests")
    monkeypatch.setenv("AGY_BRIDGE_BIN", "real-agy-bridge-is-not-allowed-in-tests")
    monkeypatch.setenv("CODEX_BIN", "real-codex-is-not-allowed-in-tests")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A temp home (`wr init`) with tests/data/lantern-coast imported as the project "lantern-coast"."""
    from wroom.home import import_project, init_home
    root, _ = init_home(tmp_path / "home")
    import_project(root, SAMPLE_PROJECT, name="Lantern Coast", slug=PROJECT)
    return root


@pytest.fixture
def project_dir(home: Path) -> Path:
    """The sample project's folder in the temp home; tests may change it freely."""
    return home / "projects" / PROJECT


@dataclass
class FakeAgents:
    claude: Path
    agy: Path
    codex: Path
    log: Path

    def calls(self) -> list[dict]:
        """Every call made to a fake so far: {"bin", "argv", "cwd", "tty"}."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def fake_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeAgents:
    """Point CLAUDE_BIN / AGY_BIN at the fakes and record their calls; no audio by default."""
    for name in _ENV_TO_CLEAR:
        monkeypatch.delenv(name, raising=False)
    fakes = FakeAgents(claude=FAKES / "claude", agy=FAKES / "agy", codex=FAKES / "codex",
                       log=tmp_path / "agent-calls.jsonl")
    monkeypatch.setenv("CLAUDE_BIN", str(fakes.claude))
    monkeypatch.setenv("AGY_BIN", str(fakes.agy))
    monkeypatch.setenv("CODEX_BIN", str(fakes.codex))
    monkeypatch.setenv("FAKE_AGENT_LOG", str(fakes.log))
    monkeypatch.setenv("AUTO_AUDIO", "0")
    return fakes


@pytest.fixture
def config(project_dir: Path, fake_agents: FakeAgents) -> Config:
    """Settings for the temp project_dir, with the fakes in place. Change a setting with
    `dataclasses.replace(config, …)`; fake-agent knobs (FAKE_*) are read from the environment
    at call time, so `monkeypatch.setenv` works for those."""
    return Config.from_env(home=project_dir.parent.parent, project=PROJECT)


@dataclass
class WrResult:
    code: int
    out: str
    err: str


@pytest.fixture
def run_wr(project_dir: Path, fake_agents: FakeAgents, monkeypatch: pytest.MonkeyPatch, capsys):
    """Run `wr …` in-process against the temp project_dir, with the fakes and no auto translation.
    `stdin` is fed to the command (e.g. answers for `wr approve`)."""
    import io
    import sys

    from wroom.cli import main

    monkeypatch.setenv("WR_HOME", str(project_dir.parent.parent))
    monkeypatch.setenv("WR_PROJECT", PROJECT)
    monkeypatch.setenv("AUTO_TRANSLATE", "0")

    def run(*args: str, stdin: str = "") -> WrResult:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        capsys.readouterr()
        code = main(list(args))
        captured = capsys.readouterr()
        return WrResult(code, captured.out, captured.err)

    return run


@dataclass
class FakeSpeech:
    calls: list[dict]
    real_available: object  # speech.available before it was replaced


@pytest.fixture(autouse=True)
def fake_speech(monkeypatch: pytest.MonkeyPatch) -> FakeSpeech:
    """Both speech engines are replaced in every test: nothing goes to edge-tts's servers and no
    Piper model is loaded. Each call is recorded and writes a tiny file with the real name."""
    from wroom import speech

    rec = FakeSpeech(calls=[], real_available=speech.available)

    def make(engine: str, ext: str):
        def synth(cfg, text, lang, base):
            rec.calls.append({"engine": engine, "lang": lang, "text": text, "base": base})
            out = base.with_name(base.name + ext)
            out.write_bytes(f"fake {engine} audio".encode())
            return out
        return synth

    monkeypatch.setitem(speech.SYNTH, "edge", make("edge", ".mp3"))
    monkeypatch.setitem(speech.SYNTH, "piper", make("piper", ".m4a"))
    monkeypatch.setattr(speech, "available", lambda cfg, engine: engine in speech.ENGINES)
    return rec
