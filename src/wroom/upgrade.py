"""Home and project formats, and `wr upgrade`.

`format = N` at the top of wroom.toml and of each project.toml says which layout the
folder has. This wr writes FORMAT and reads anything up to it; a newer format (made by a newer
wr) is refused, with a hint to update. An older one still works, and `wr upgrade` brings it up to
date, one step at a time, changing only what each step needs (comments and settings are kept).

There are no steps yet: format 1 is the first released layout. Until a release, a layout
change just changes format 1 (nobody has a room to upgrade).

To add a step: bump FORMAT in home.py, add a function to HOME_STEPS and/or PROJECT_STEPS for the
old number, and a test that upgrades a folder in the old layout.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from pathlib import Path

from wroom.config import HOME_FILE, PROJECT_FILE, PROJECTS, ConfigError, list_projects

_FORMAT_LINE = re.compile(r"^format\s*=\s*\d+[^\n]*$", re.M)


def current() -> int:
    from wroom.home import FORMAT
    return FORMAT


def read_format(path: Path) -> int | None:
    """The `format` number of a wroom.toml or project.toml (None: missing or unreadable)."""
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8")).get("format")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def check_not_newer(path: Path, what: str) -> None:
    """ConfigError if `path` was made by a newer wr than this one."""
    found = read_format(path)
    if found is not None and found > current():
        raise ConfigError(f"{what} has format {found}, made by a newer wroom (this one knows up to "
                          f"{current()}). Update it: uv tool upgrade wroom")


def outdated(home: Path) -> list[str]:
    """What `wr upgrade` would bring up to date: "wroom.toml", "projects/<slug>", …"""
    out = []
    if (read_format(home / HOME_FILE) or 1) < current():
        out.append(HOME_FILE)
    for slug in list_projects(home):
        if (read_format(home / PROJECTS / slug / PROJECT_FILE) or 1) < current():
            out.append(f"{PROJECTS}/{slug}")
    return out


# --- the steps -------------------------------------------------------------------------------------
# HOME_STEPS[n] / PROJECT_STEPS[n] take a home / project folder from format n to n + 1 and return
# what they changed, one short line each, e.g. ".gitignore: added exports/".

HOME_STEPS: dict[int, Callable[[Path], list[str]]] = {}
PROJECT_STEPS: dict[int, Callable[[Path], list[str]]] = {}


def _set_format(path: Path, n: int) -> None:
    text = path.read_text(encoding="utf-8")
    if _FORMAT_LINE.search(text):
        text = _FORMAT_LINE.sub(f"format = {n}", text, count=1)
    else:
        text = f"format = {n}\n" + text
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _run(path: Path, what: str, folder: Path, steps: dict[int, Callable[[Path], list[str]]],
         dry_run: bool) -> list[str]:
    check_not_newer(path, what)
    found = read_format(path) or 1
    if found >= current():
        return []
    done = [f"{what}: format {found} → {current()}"]
    if dry_run:
        return done
    for n in range(found, current()):
        if step := steps.get(n):
            done += [f"  {change}" for change in step(folder)]
        _set_format(path, n + 1)  # after each step: an interrupted upgrade resumes where it stopped
    return done


def upgrade(home: Path, dry_run: bool = False) -> list[str]:
    """Bring the home and every project up to the current format. Returns what changed (or, with
    dry_run, what would); empty when everything is current."""
    out = _run(home / HOME_FILE, HOME_FILE, home, HOME_STEPS, dry_run)
    for slug in list_projects(home):
        folder = home / PROJECTS / slug
        out += _run(folder / PROJECT_FILE, f"{PROJECTS}/{slug}", folder, PROJECT_STEPS, dry_run)
    return out
