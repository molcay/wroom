"""Project types: what kind of story a project is (`type = "game"` in project.toml).

Each type is a file in `wroom/templates/types/<type>.toml`: its brief's sections (which
make a new project's BRIEF.md and the web UI's brief form) and the words for it. Only `game`
exists now; adding a type means adding its file.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

DEFAULT_TYPE = "game"


class ProjectTypeError(ValueError):
    pass


@dataclass(frozen=True)
class BriefSection:
    title: str
    hint: str = ""
    fields: tuple[str, ...] = ()
    empty: str | None = None   # what an empty section holds; default: *hint*, or TBD

    @property
    def placeholder(self) -> str:
        if self.empty is not None:
            return self.empty
        return f"*{self.hint}*" if self.hint else "TBD"


@dataclass(frozen=True)
class ProjectType:
    key: str
    name: str
    noun: str
    title: str                 # the brief's heading, with {name}
    preamble: str
    brief: tuple[BriefSection, ...]
    topics: tuple[str, ...] = ()  # the topic plan, in order


def _folder():
    return files("wroom") / "templates" / "types"


def available() -> list[str]:
    return sorted(p.name.removesuffix(".toml") for p in _folder().iterdir() if p.name.endswith(".toml"))


@cache
def project_type(key: str) -> ProjectType:
    if key not in available():
        raise ProjectTypeError(f"unknown project type {key!r} (types: {', '.join(available())})")
    data = tomllib.loads((_folder() / f"{key}.toml").read_text(encoding="utf-8"))
    sections = tuple(BriefSection(s["title"], s.get("hint", ""), tuple(s.get("fields", ())), s.get("empty"))
                     for s in data["brief"])
    topics = tuple(t["title"] for t in data.get("topics", ()))
    return ProjectType(key, data["name"], data["noun"], data["title"], data.get("preamble", ""), sections, topics)
