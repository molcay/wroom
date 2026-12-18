"""Homes and projects: `wr init`, `wr new`, `wr import`, `wr projects`.

A home is any folder with `wroom.toml`; each folder in its `projects/` with a
`project.toml` is one story, laid out from the template in `wroom/templates/project/`.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from dataclasses import dataclass
from datetime import datetime
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from wroom.config import AGENT_NAMES, CAN_EDIT, HOME_FILE, PROJECT_FILE, PROJECTS, ConfigError, is_home, list_projects
from wroom.brief import blank
from wroom.languages import KNOWN, SOURCE
from wroom.project_types import DEFAULT_TYPE, ProjectTypeError, project_type
from wroom.session import session_files, slugify, today, translation_lang

FORMAT = 1  # the layout version of homes and projects; bump it with a step in upgrade.py

SLUG_OK = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")

HOME_TOML = f"""\
# This folder is a writers' room: each folder in projects/ is one story. Run `wr --help` here.
format = {FORMAT}

# Settings here apply to every project; a project's project.toml overrides them, and
# environment variables (e.g. SPEED=1.3) override both. The sections are the same as in
# project.toml ([roles], [translation], [audio], [agents]), for example:
#
# [agents]
# claude_model = "opus"
#
# [audio]
# engine = "edge"

# [git]                   # commit each project's changes in this folder's git repository (never pushes):
# commit = "session"      # off (default); session: after each session, bible update or translation;
#                         # decision: also after each decision, answer or brief change

[webui]                   # only here, not in project.toml
# host = "0.0.0.0"        # 127.0.0.1: this computer only
# port = 8787
"""

HOME_GITIGNORE = [
    "# writers' room: the web UI login, the speech engines' voices, job logs, exports and audio (regenerable)",
    ".webui-auth",
    ".tts/",
    ".logs/",
    "exports/",
    "projects/*/discussion/audio/",
    ".DS_Store",
]

HOME_README = """\
# Writers' room

Two AI agents discuss your story in turns; you lock the decisions. Each folder in `projects/`
is one story.

- `wr new "My story"`: start a project, then fill in its `BRIEF.md`.
- `wr session "Core premise" 3 -p <project>`: a discussion session of 3 rounds.
- `wr approve -p <project>`: lock the proposals you agree with into `DECISIONS.md`.
- `wr bible -p <project>`: have the bible updated from the decisions.
- `wr webui --set-password`, then `wr webui`: the same from a browser.

Inside a project's folder `-p` isn't needed, nor when the room has a single project.
"""

# Claude Code loads CLAUDE.md from every folder above the one it runs in. The room's agents get
# exact paths on each call (Config.outside_claude_md); this file covers running `claude` yourself
# in a project, by the home's folder name.
CLAUDE_SETTINGS_ALLOW = ["Bash(wr ask:*)"]  # the /ask-critic command


class ProjectError(Exception):
    pass


@dataclass(frozen=True)
class ProjectInfo:
    slug: str
    name: str
    created: str
    sessions: int
    decisions: int


# --- helpers -----------------------------------------------------------------------------------

def _template() -> Traversable:
    return files("wroom") / "templates" / "project"


def _copy_template(src: Traversable, dest: Path, fill: dict[str, str]) -> None:
    """Copy the template; `_claude` becomes `.claude` (dot-folders don't survive packaging) and
    `{{key}}` in Markdown files becomes fill[key] (the project's name, the agents' names)."""
    dest.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dest / (".claude" if item.name == "_claude" else item.name)
        if item.is_dir():
            _copy_template(item, target, fill)
        elif item.name.endswith(".md"):
            text = item.read_text(encoding="utf-8")
            for key, value in fill.items():
                text = text.replace("{{" + key + "}}", value)
            target.write_text(text, encoding="utf-8")
        else:
            target.write_bytes(item.read_bytes())


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def project_toml(name: str, created: str, languages: list[str] | None = None,
                 lead: str = "claude", critic: str = "gemini", kind: str = DEFAULT_TYPE) -> str:
    langs = ", ".join(_toml_str(code) for code in languages or [])
    voices = (languages or ["tr"])[0]
    return f"""\
# A writers'-room project: its name, and settings for it alone. A setting left out (or commented
# out) comes from the room's wroom.toml, else the default shown; environment variables
# (e.g. SPEED=1.3) override both.
format = {FORMAT}
name = {_toml_str(name)}
created = {_toml_str(created)}
type = {_toml_str(kind)}           # what kind of story: it chooses the brief's sections (only "game" so far)

[roles]                   # who fills each seat, and the titles they get; ROLES.md describes the roles
lead_agent = "{lead}"{" " * (10 - len(lead))}# writes, edits the bible, sums up: claude or codex
critic_agent = "{critic}"{" " * (8 - len(critic))}# critiques, reviews the bible: claude, gemini or codex
lead = "Lead Writer & Bible Editor"
critic = "Critic & Systems Designer"

[translation]
languages = [{langs}]{" " * max(1, 12 - len(langs))}# each session is also translated into these, e.g. ["tr", "de"]
# auto = true             # translate after every session (or by hand: wr translate)
# translator = "claude"   # or "gemini" or "codex"
# [translation.names]     # names for languages wroom doesn't know
# xx = "Klingon"

[audio]
# auto = true             # record audio after every session (or by hand: wr listen)
# engine = "auto"         # auto, edge or piper
# speed = 1.15
# [audio.voices.{voices}]       # voices per language; `wr setup-tts` downloads the Piper ones
# edge = "{KNOWN.get(voices, KNOWN["tr"]).edge or "<edge voice>"}"
# piper = "{KNOWN.get(voices, KNOWN["tr"]).piper or "<piper voice>"}"

[agents]
# claude_model = ""       # e.g. "opus"; empty: each CLI's own default
# gemini_model = ""       # see `agy models`
# codex_model = ""
# timeout = 600           # seconds to wait for one reply
"""


def _glossaries() -> Traversable:
    return files("wroom") / "templates" / "glossaries"


def check_languages(codes: list[str]) -> list[str]:
    """Known language codes, without repeats; English is the sessions' own language."""
    out = []
    for code in codes:
        if code == SOURCE:
            raise ProjectError("Sessions are written in English already: --translate takes the other languages.")
        if code not in KNOWN:
            known = ", ".join(c for c in KNOWN if c != SOURCE)
            raise ProjectError(f"wr new doesn't know the language {code!r} (it knows: {known}). Add another "
                               "one to project.toml afterwards, with its name in [translation.names].")
        if code not in out:
            out.append(code)
    return out


def write_glossary(project_dir: Path, code: str, name: str) -> Path | None:
    """glossary-<code>.md from the template for that language (or the generic one); never overwrites."""
    dest = project_dir / f"glossary-{code}.md"
    if dest.exists():
        return None
    own = _glossaries() / f"{code}.md"
    text = own.read_text(encoding="utf-8") if own.is_file() else (_glossaries() / "generic.md").read_text(encoding="utf-8")
    dest.write_text(text.replace("{{language}}", name).replace("{{code}}", code), encoding="utf-8")
    return dest


def claude_settings(home: Path, existing: dict | None = None) -> dict:
    """The project's .claude/settings.json: keep what is there, set the excludes for this home."""
    settings = dict(existing or {})
    settings["claudeMdExcludes"] = [f"**/{home.name}/{f}" for f in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")]
    allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    for rule in CLAUDE_SETTINGS_ALLOW:
        if rule not in allow:
            allow.append(rule)
    return settings


def write_claude_settings(home: Path, project_dir: Path) -> None:
    path = project_dir / ".claude" / "settings.json"
    existing = None
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            existing = None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(claude_settings(home, existing), indent=2) + "\n", encoding="utf-8")


def _home_for(path: Path) -> Path:
    if not is_home(path):
        raise ConfigError(f"{path} is not a writers' room (no {HOME_FILE}). Create one with: wr init")
    return path


def choose_slug(home: Path, name: str, slug: str | None) -> str:
    slug = slug.strip() if slug else slugify(name)
    if not SLUG_OK.match(slug):
        raise ProjectError(f"A project's folder name takes a-z, 0-9 and '-' (at most 50), got {slug!r}.")
    if (home / PROJECTS / slug).exists():
        raise ProjectError(f"projects/{slug} already exists. Pick another name or pass --slug.")
    return slug


# --- commands ----------------------------------------------------------------------------------

def init_home(folder: Path) -> tuple[Path, bool]:
    """Make `folder` a home (creating it if needed). Returns (home, created); an existing home is
    left as it is, except that missing pieces (projects/, .gitignore lines) are added."""
    home = folder.expanduser().resolve()
    if home.exists() and not home.is_dir():
        raise ConfigError(f"{home} is not a folder")
    created = not is_home(home)
    home.mkdir(parents=True, exist_ok=True)
    if created:
        (home / HOME_FILE).write_text(HOME_TOML, encoding="utf-8")
    (home / PROJECTS).mkdir(exist_ok=True)
    if not (home / "README.md").exists():
        (home / "README.md").write_text(HOME_README, encoding="utf-8")
    gi = home / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    missing = [line for line in HOME_GITIGNORE if line not in have]
    if missing and any(not line.startswith("#") for line in missing):
        text = gi.read_text(encoding="utf-8") if gi.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        if text:
            text += "\n"
        gi.write_text(text + "\n".join(missing) + "\n", encoding="utf-8")
    return home, created


def check_seats(lead: str, critic: str) -> None:
    for seat, agent in (("lead", lead), ("critic", critic)):
        if agent not in AGENT_NAMES:
            raise ProjectError(f"--{seat} takes {', '.join(AGENT_NAMES)}, got {agent!r}")
    if lead == critic:
        raise ProjectError("The lead and the critic must be two different agents.")
    if lead not in CAN_EDIT:
        raise ProjectError(f"The lead edits the bible, so it must be {' or '.join(sorted(CAN_EDIT))}, not {lead!r}.")


def new_project(home: Path, name: str, slug: str | None = None, now: datetime | None = None,
                translations: list[str] | None = None, lead: str = "claude", critic: str = "gemini",
                kind: str = DEFAULT_TYPE) -> Path:
    """Create projects/<slug>/ from the template and return its folder. `translations`: language
    codes every session is also translated into (each gets a glossary-<code>.md); `kind`: the
    project type, which writes BRIEF.md."""
    home = _home_for(home)
    name = " ".join(name.split())
    if not name:
        raise ProjectError('Give the project a name, e.g.: wr new "The Lantern Coast"')
    langs = check_languages(translations or [])
    check_seats(lead, critic)
    try:
        ptype = project_type(kind)
    except ProjectTypeError as e:
        raise ProjectError(str(e)) from None
    slug = choose_slug(home, name, slug)
    dest = home / PROJECTS / slug
    tmp = home / PROJECTS / f".{slug}.part"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        _copy_template(_template(), tmp, {"name": name, "lead_name": AGENT_NAMES[lead],
                                          "critic_name": AGENT_NAMES[critic]})
        (tmp / "BRIEF.md").write_text(blank(ptype, name), encoding="utf-8")
        for code in langs:
            write_glossary(tmp, code, KNOWN[code].name)
        (tmp / PROJECT_FILE).write_text(project_toml(name, today(now), langs, lead, critic, kind), encoding="utf-8")
        write_claude_settings(home, tmp)
        tmp.rename(dest)  # a half-made project never shows up in projects/
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


def import_project(home: Path, source: Path, name: str | None = None, slug: str | None = None,
                   now: datetime | None = None) -> Path:
    """Copy an existing project folder (e.g. from another writers' room) into projects/<slug>/.
    The source is left untouched; the copy gets project.toml and this home's Claude settings."""
    home = _home_for(home)
    source = source.expanduser().resolve()
    if not (source / "AGENTS.md").is_file():
        raise ProjectError(f"{source} doesn't look like a writers' room project (no AGENTS.md).")
    if (source / PROJECT_FILE).exists():
        raise ProjectError(f"{source} is already a project; copy its folder into projects/ instead.")
    if (home / PROJECTS).resolve() in (source, *source.parents):
        raise ProjectError(f"{source} is already inside this room's projects/.")
    name = " ".join((name or source.name).split())
    slug = choose_slug(home, name, slug)
    dest = home / PROJECTS / slug
    tmp = home / PROJECTS / f".{slug}.part"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        shutil.copytree(source, tmp, ignore=shutil.ignore_patterns(".DS_Store"))
        langs = found_languages(tmp)
        (tmp / PROJECT_FILE).write_text(project_toml(name, today(now), langs), encoding="utf-8")
        write_claude_settings(home, tmp)
        tmp.rename(dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


def found_languages(folder: Path) -> list[str]:
    """The translation languages a room folder already uses: its glossary-<code>.md files and the
    <session>.<code>.md copies in discussion/. Only codes wroom knows by name."""
    codes = [p.name.removeprefix("glossary-").removesuffix(".md") for p in folder.glob("glossary-*.md")]
    disc = folder / "discussion"
    if disc.is_dir():
        codes += [c for p in disc.glob("*.md") if (c := translation_lang(p))]
    return sorted({c for c in codes if c in KNOWN and c != SOURCE})


def read_project(home: Path, slug: str) -> ProjectInfo:
    folder = home / PROJECTS / slug
    try:
        data = tomllib.loads((folder / PROJECT_FILE).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ProjectError(f"projects/{slug}/{PROJECT_FILE} can't be read: {e}") from e
    disc = folder / "discussion"
    sessions = len(session_files(disc)) \
        if disc.is_dir() else 0
    decisions_file = folder / "DECISIONS.md"
    decisions = len(re.findall(r"^- \*\*D-\d+", decisions_file.read_text(encoding="utf-8"), re.M)) \
        if decisions_file.is_file() else 0
    return ProjectInfo(slug=slug, name=str(data.get("name") or slug), created=str(data.get("created") or ""),
                       sessions=sessions, decisions=decisions)


def projects(home: Path) -> list[ProjectInfo]:
    return [read_project(home, slug) for slug in list_projects(home)]
