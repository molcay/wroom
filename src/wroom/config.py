"""Paths and settings, in one place.

Everything is read once into a `Config` and passed down explicitly, so tests can build a
`Config` for a temporary home and nothing reads the environment behind their back.

Settings come in layers, each overriding the one before: the defaults here, the home's
`wroom.toml`, the project's `project.toml`, then environment variables (ENV_SETTINGS).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from wroom.languages import SOURCE, Language, LanguageError, language
from wroom.project_types import DEFAULT_TYPE, ProjectType, ProjectTypeError, project_type

DEFAULT_AGENT_TIMEOUT = 600.0  # seconds per agent call


class ConfigError(Exception):
    pass


# The agents a role can be filled by: the key used in settings → the name in session headings
# ("### Codex — round 2"). Only agents that can edit files may be the lead (it writes the bible).
AGENT_NAMES = {"claude": "Claude", "gemini": "Gemini", "codex": "Codex"}
CAN_EDIT = {"claude", "codex"}


HOME_FILE = "wroom.toml"     # marks a home: a folder of projects
PROJECT_FILE = "project.toml"      # marks a project inside home/projects/
PROJECTS = "projects"


def is_home(p: Path) -> bool:
    return (p / HOME_FILE).is_file()


def find_home(env: dict[str, str] | None = None, cwd: Path | None = None) -> Path:
    """The home: $WR_HOME, else the nearest folder at or above cwd that holds wroom.toml."""
    env = os.environ if env is None else env
    if env.get("WR_HOME"):
        home = Path(env["WR_HOME"]).expanduser().resolve()
        if not is_home(home):
            raise ConfigError(f"WR_HOME={home} is not a writers' room (no {HOME_FILE}). Create one with: wr init")
        return home
    here = (cwd or Path.cwd()).resolve()
    for p in (here, *here.parents):
        if is_home(p):
            return p
    raise ConfigError(f"No writers' room here or above (no {HOME_FILE}). "
                      "Create one with:  wr init   or set WR_HOME to its folder.")


def list_projects(home: Path) -> list[str]:
    """The slugs of the projects in a home, sorted."""
    folder = home / PROJECTS
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if (p / PROJECT_FILE).is_file())


def find_project(home: Path, wanted: str | None, env: dict[str, str] | None = None,
                 cwd: Path | None = None) -> str | None:
    """The project to work on: `wanted` (--project), else $WR_PROJECT, else the project the current
    folder is in, else the only project. None when it can't be told; ConfigError if a named one is missing."""
    env = os.environ if env is None else env
    name = wanted or env.get("WR_PROJECT") or ""
    projects = list_projects(home)
    if name:
        if name not in projects:
            known = ", ".join(projects) or "none yet"
            raise ConfigError(f"No project {name!r} in {home / PROJECTS} (projects: {known}).")
        return name
    here = (cwd or Path.cwd()).resolve()
    try:
        rel = here.relative_to((home / PROJECTS).resolve())
    except ValueError:
        rel = None
    if rel is not None and rel.parts and rel.parts[0] in projects:
        return rel.parts[0]
    return projects[0] if len(projects) == 1 else None


@dataclass(frozen=True)
class Config:
    home: Path
    project: str | None = None         # the project's folder name in home/projects/
    project_type: str = DEFAULT_TYPE   # `type` in project.toml: game, …

    # agents
    claude_bin: str = "claude"
    agy_bin: str = "agy"
    agy_bridge_bin: str = "agy-bridge"
    codex_bin: str = "codex"
    pandoc_bin: str = "pandoc"         # only for `wr export --format pdf`
    claude_model: str = ""
    gemini_model: str = ""
    codex_model: str = ""
    gemini_mode: str = "auto"          # auto | pty | plain | bridge
    agent_timeout: float = DEFAULT_AGENT_TIMEOUT

    # roles: which agent fills each seat, and the titles they are given in every prompt
    lead_agent: str = "claude"         # writes, edits the bible, writes the synthesis
    critic_agent: str = "gemini"       # critiques, reviews the bible, answers `wr ask`
    lead_role: str = "Lead Writer & Bible Editor"
    critic_role: str = "Critic & Systems Designer"

    # translation: every session is also translated into these languages
    languages: tuple[str, ...] = ()
    language_names: dict[str, str] = field(default_factory=dict, hash=False)  # for codes not in KNOWN
    translator: str = "claude"         # claude | gemini
    auto_translate: bool = True

    # audio
    auto_audio: bool = True
    tts_engine: str = "auto"           # auto | edge | piper
    speed: float = 1.15
    voices: dict[str, dict[str, str]] = field(default_factory=dict, hash=False)  # {"tr": {"edge": …}}

    # git: commit the project's changes in the home's repository after a session / any canon change
    git_commit: str = "off"            # off | session | decision

    # web UI
    webui_host: str = "0.0.0.0"
    webui_port: int = 8787

    # --- paths -----------------------------------------------------------------------------
    @property
    def project_dir(self) -> Path:
        """The project's folder: the agents run in it and must see nothing above it."""
        if not self.project:
            projects = list_projects(self.home)
            if not projects:
                raise ConfigError('This writers\' room has no projects yet. Create one with:  wr new "My story"')
            raise ConfigError("Which project? Pass --project <name> or set WR_PROJECT "
                              f"(projects: {', '.join(projects)}).")
        return self.home / PROJECTS / self.project

    @property
    def discussion(self) -> Path:
        return self.project_dir / "discussion"

    @property
    def audio(self) -> Path:
        return self.discussion / "audio"

    @property
    def decisions_file(self) -> Path:
        return self.project_dir / "DECISIONS.md"

    @property
    def open_questions_file(self) -> Path:
        return self.project_dir / "OPEN_QUESTIONS.md"

    @property
    def glossary_tr(self) -> Path:
        return self.project_dir / "glossary-tr.md"

    @property
    def piper_voices(self) -> Path:
        return self.home / ".tts" / "piper-voices"

    @property
    def webui_auth_file(self) -> Path:
        return self.home / ".webui-auth"

    @property
    def outside_claude_md(self) -> list[Path]:
        """The CLAUDE.md files Claude Code would load from the folders above the project
        (the home, and wherever the home sits): the room's agents must never see them.
        The user's own ~/.claude/CLAUDE.md is left alone."""
        user_memory = Path.home() / ".claude" / "CLAUDE.md"
        out: list[Path] = []
        for folder in self.project_dir.resolve().parents:
            for f in (folder / "CLAUDE.md", folder / "CLAUDE.local.md", folder / ".claude" / "CLAUDE.md"):
                if f != user_memory:
                    out.append(f)
        return out

    # --- seats ------------------------------------------------------------------------------
    @property
    def lead_name(self) -> str:
        return AGENT_NAMES[self.lead_agent]

    @property
    def critic_name(self) -> str:
        return AGENT_NAMES[self.critic_agent]

    def agent_for(self, name: str) -> str:
        """The agent key behind a speaker name in a session ("Codex" → "codex")."""
        for key, shown in AGENT_NAMES.items():
            if shown == name:
                return key
        raise ConfigError(f"unknown speaker {name!r}")

    @property
    def type(self) -> ProjectType:
        return project_type(self.project_type)

    @property
    def brief_file(self) -> Path:
        return self.project_dir / "BRIEF.md"

    # --- languages and voices --------------------------------------------------------------
    def language(self, code: str) -> Language:
        try:
            return language(code, self.language_names)
        except LanguageError as e:
            raise ConfigError(str(e)) from None

    @property
    def translations(self) -> list[Language]:
        """The project's translation languages, in the order project.toml lists them."""
        return [self.language(code) for code in self.languages]

    def voice(self, engine: str, code: str) -> str:
        """The voice for an engine and language: [audio.voices.<code>], else the built-in one."""
        voice = self.voices.get(code, {}).get(engine) or getattr(self.language(code), engine)
        if not voice:
            raise ConfigError(f"No {engine} voice for {self.language(code).name}: set one in project.toml, "
                              f'e.g. [audio.voices.{code}] {engine} = "<voice name>"')
        return voice

    # --- construction ----------------------------------------------------------------------
    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, home: Path | None = None,
                 project: str | None = None, cwd: Path | None = None) -> "Config":
        """Settings for a home and project: see the module docstring for the layers.
        `project` is the --project option; see find_project."""
        env = dict(os.environ if env is None else env)
        home = Path(home).resolve() if home else find_home(env, cwd)
        slug = find_project(home, project, env, cwd)
        from wroom.upgrade import check_not_newer
        check_not_newer(home / HOME_FILE, f"The writers' room {home}")
        layers = [read_settings(home / HOME_FILE, home_file=True)]
        ptype = DEFAULT_TYPE
        if slug:
            check_not_newer(home / PROJECTS / slug / PROJECT_FILE, f"projects/{slug}")
            layers.append(read_settings(home / PROJECTS / slug / PROJECT_FILE, home_file=False))
            ptype = read_type(home / PROJECTS / slug / PROJECT_FILE)
        st = merge_settings(*layers, env_settings(env))
        roles, agents, tr, audio, webui, git = (st.get(k, {}) for k in ("roles", "agents", "translation", "audio",
                                                                         "webui", "git"))

        mode = agents.get("gemini_mode", "auto")
        _one_of("GEMINI_MODE / [agents] gemini_mode", mode, ("auto", "pty", "plain", "bridge"))
        agent_keys = tuple(AGENT_NAMES)
        lead, critic = roles.get("lead_agent", "claude"), roles.get("critic_agent", "gemini")
        _one_of("[roles] lead_agent", lead, agent_keys)
        _one_of("[roles] critic_agent", critic, agent_keys)
        if lead == critic:
            raise ConfigError(f"[roles] lead_agent and critic_agent are both {lead!r}: the room needs two different agents")
        if lead not in CAN_EDIT:
            raise ConfigError(f"[roles] lead_agent can't be {lead!r}: the lead edits the bible, and only "
                              f"{' and '.join(sorted(CAN_EDIT))} can edit files")
        translator = tr.get("translator", "claude")
        _one_of("TRANSLATOR / [translation] translator", translator, agent_keys)
        git_commit = git.get("commit", "off")
        _one_of("WR_GIT_COMMIT / [git] commit", git_commit, ("off", "session", "decision"))
        tts_engine = audio.get("engine", "auto")
        _one_of("TTS_ENGINE / [audio] engine", tts_engine, ("auto", "edge", "piper"))
        codes = tuple(dict.fromkeys(tr.get("languages", [])))
        if SOURCE in codes:
            raise ConfigError(f"[translation] languages: sessions are written in English already; drop {SOURCE!r}")
        cfg = cls(
            home=home,
            project=slug,
            project_type=ptype,
            claude_bin=env.get("CLAUDE_BIN") or "claude",
            agy_bin=env.get("AGY_BIN") or "agy",
            agy_bridge_bin=env.get("AGY_BRIDGE_BIN") or "agy-bridge",
            codex_bin=env.get("CODEX_BIN") or "codex",
            pandoc_bin=env.get("PANDOC_BIN") or "pandoc",
            git_commit=git_commit,
            claude_model=agents.get("claude_model", ""),
            gemini_model=agents.get("gemini_model", ""),
            codex_model=agents.get("codex_model", ""),
            gemini_mode=mode,
            agent_timeout=agents.get("timeout", DEFAULT_AGENT_TIMEOUT),
            lead_agent=lead,
            critic_agent=critic,
            lead_role=roles.get("lead") or cls.lead_role,
            critic_role=roles.get("critic") or cls.critic_role,
            languages=codes,
            language_names=dict(tr.get("names", {})),
            translator=translator,
            auto_translate=tr.get("auto", True),
            auto_audio=audio.get("auto", True),
            tts_engine=tts_engine,
            speed=audio.get("speed", 1.15),
            voices={code: dict(v) for code, v in audio.get("voices", {}).items()},
            webui_host=webui.get("host", "0.0.0.0"),
            webui_port=webui.get("port", 8787),
        )
        for code in codes:  # an unknown language without a name fails here, not mid-session
            try:
                cfg.language(code)
            except ConfigError as e:
                raise ConfigError(f"[translation] languages: {e}") from None
        return cfg


# --- settings files ----------------------------------------------------------------------------

STR, BOOL, NUM, INT, STRS, STRMAP, VOICES = "text", "true or false", "a number", "a whole number", \
    "a list of texts", "a table of texts", "a table of [audio.voices.<language>] tables"

SCHEMA: dict[str, dict[str, str]] = {
    "roles": {"lead": STR, "critic": STR, "lead_agent": STR, "critic_agent": STR},
    "agents": {"claude_model": STR, "gemini_model": STR, "codex_model": STR, "gemini_mode": STR, "timeout": NUM},
    "translation": {"languages": STRS, "names": STRMAP, "auto": BOOL, "translator": STR},
    "audio": {"auto": BOOL, "engine": STR, "speed": NUM, "voices": VOICES},
    "webui": {"host": STR, "port": INT},
    "git": {"commit": STR},
}
HOME_ONLY = {"webui"}
TOP_LEVEL = {"format", "name", "created", "type"}

# environment variable → (section, key, kind); they override both files
ENV_SETTINGS: dict[str, tuple[str, str, str]] = {
    "CLAUDE_MODEL": ("agents", "claude_model", STR),
    "GEMINI_MODEL": ("agents", "gemini_model", STR),
    "CODEX_MODEL": ("agents", "codex_model", STR),
    "GEMINI_MODE": ("agents", "gemini_mode", STR),
    "AGENT_TIMEOUT": ("agents", "timeout", NUM),
    "AUTO_TRANSLATE": ("translation", "auto", BOOL),
    "TRANSLATOR": ("translation", "translator", STR),
    "AUTO_AUDIO": ("audio", "auto", BOOL),
    "TTS_ENGINE": ("audio", "engine", STR),
    "SPEED": ("audio", "speed", NUM),
    "WEBUI_HOST": ("webui", "host", STR),
    "WEBUI_PORT": ("webui", "port", INT),
    "WR_GIT_COMMIT": ("git", "commit", STR),
}
ENV_VOICES = {"EDGE_VOICE_EN": ("en", "edge"), "EDGE_VOICE_TR": ("tr", "edge"),
              "PIPER_VOICE_EN": ("en", "piper"), "PIPER_VOICE_TR": ("tr", "piper")}


def _one_of(what: str, value: str, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise ConfigError(f"{what} must be {', '.join(allowed[:-1])} or {allowed[-1]}, got {value!r}")


def _check(kind: str, value: object) -> bool:
    if kind == STR:
        return isinstance(value, str)
    if kind == BOOL:
        return isinstance(value, bool)
    if kind == NUM:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    if kind == INT:
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 65536
    if kind == STRS:
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    if kind == STRMAP:
        return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())
    if kind == VOICES:
        return isinstance(value, dict) and all(
            isinstance(v, dict) and set(v) <= {"edge", "piper"} and all(isinstance(x, str) for x in v.values())
            for v in value.values())
    raise AssertionError(kind)


def read_settings(path: Path, home_file: bool) -> dict:
    """The settings tables of wroom.toml or project.toml, checked against SCHEMA."""
    where = path.name if home_file else f"{path.parent.name}/{path.name}"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{where} can't be read: {e}") from e
    out: dict = {}
    for section, table in data.items():
        if section in TOP_LEVEL:
            continue
        if section not in SCHEMA or (section in HOME_ONLY and not home_file):
            known = ", ".join(f"[{s}]" for s in SCHEMA if home_file or s not in HOME_ONLY)
            raise ConfigError(f"{where}: unknown setting {section!r} (the settings are {known})")
        if not isinstance(table, dict):
            raise ConfigError(f"{where}: {section} must be a table: [{section}]")
        for key, value in table.items():
            kind = SCHEMA[section].get(key)
            if kind is None:
                raise ConfigError(f"{where}: unknown setting {key!r} in [{section}] "
                                  f"(it takes {', '.join(SCHEMA[section])})")
            if not _check(kind, value):
                raise ConfigError(f"{where}: [{section}] {key} must be {kind}, got {value!r}")
        out[section] = table
    return out


def read_type(path: Path) -> str:
    """A project's type (`type = "game"` at the top of project.toml; without one: game)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return DEFAULT_TYPE  # read_settings reports a broken file
    key = data.get("type", DEFAULT_TYPE)
    try:
        project_type(str(key))
    except ProjectTypeError as e:
        raise ConfigError(f"{path.parent.name}/{path.name}: {e}") from None
    return str(key)


def _parse_env(name: str, kind: str, raw: str) -> object:
    if kind == BOOL:
        return raw not in ("0", "false", "no", "off")
    if kind in (NUM, INT):
        try:
            value = float(raw) if kind == NUM else int(raw)
        except ValueError:
            raise ConfigError(f"{name} must be {kind}, got {raw!r}") from None
        if not _check(kind, value):
            raise ConfigError(f"{name} must be {kind}, got {raw!r}")
        return value
    return raw


def env_settings(env: dict[str, str]) -> dict:
    out: dict = {}
    for name, (section, key, kind) in ENV_SETTINGS.items():
        if env.get(name):
            out.setdefault(section, {})[key] = _parse_env(name, kind, env[name])
    for name, (code, engine) in ENV_VOICES.items():
        if env.get(name):
            out.setdefault("audio", {}).setdefault("voices", {}).setdefault(code, {})[engine] = env[name]
    return out


def merge_settings(*layers: dict) -> dict:
    """Later layers win, key by key; [translation.names] and [audio.voices.<code>] merge too."""
    out: dict = {}
    for layer in layers:
        for section, table in layer.items():
            target = out.setdefault(section, {})
            for key, value in table.items():
                if key == "names":
                    target[key] = {**target.get(key, {}), **value}
                elif key == "voices":
                    voices = {code: dict(v) for code, v in target.get(key, {}).items()}
                    for code, v in value.items():
                        voices[code] = {**voices.get(code, {}), **v}
                    target[key] = voices
                else:
                    target[key] = value
    return out
