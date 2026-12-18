"""What a release needs, checked on every run so a tag never fails half-way: one version
everywhere, a changelog section for it, the licence, and the package data in the source tree."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import wroom

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_one_version_everywhere():
    version = PYPROJECT["project"]["version"]
    assert wroom.__version__ == version
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$", changelog, re.M), \
        f"CHANGELOG.md needs a '## [{version}] - <date>' section"
    assert "## [Unreleased]" in changelog


def test_licence_and_metadata():
    project = PYPROJECT["project"]
    assert project["license"] == "MIT" and project["license-files"] == ["LICENSE"]
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    assert project["readme"] == "README.md" and project["scripts"] == {"wr": "wroom.cli:main", "wroom": "wroom.cli:main"}
    pythons = {c.rsplit(" ", 1)[1] for c in project["classifiers"] if c.startswith("Programming Language :: Python :: 3.")}
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert pythons == set(re.search(r"python: \[(.*)\]", ci).group(1).replace('"', "").replace(" ", "").split(","))


def test_package_data_is_in_the_package():
    pkg = ROOT / "src" / "wroom"
    for rel in ("templates/project/AGENTS.md", "templates/types/game.toml", "webui/static/index.html",
                "webui/static/vendor/marked.umd.js"):
        assert (pkg / rel).is_file(), rel
