"""What a release needs, checked on every run so a tag never fails half-way: one version
everywhere, a changelog section for it, the licence, and the package data in the source tree."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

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


# --- the CHANGELOG checks CI runs (.github/scripts/changelog.py) --------------------------------

def _changelog_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("changelog", ROOT / ".github" / "scripts" / "changelog.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


changelog = _changelog_script()

READY = """# Changelog

## [Unreleased]

## [0.2.0] - 2027-01-10

### Changed
- Audio by parts.

## [0.1.0] - 2026-12-18

- The first release.

[0.1.0]: https://example.invalid/v0.1.0
"""


def test_a_release_needs_its_entries_and_an_empty_unreleased():
    assert changelog.release_errors(READY, "0.2.0") == []
    assert changelog.release_errors(READY, "0.3.0") == ["CHANGELOG.md has no '## [0.3.0] - <date>' section"]
    pending = READY.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Added\n- Something new.\n")
    assert changelog.release_errors(pending, "0.2.0") == \
        ["CHANGELOG.md still has entries under [Unreleased]: move them into [0.2.0]"]
    empty = READY.replace("### Changed\n- Audio by parts.\n", "### Changed\n")  # a heading is not an entry
    assert changelog.release_errors(empty, "0.2.0") == ["CHANGELOG.md's [0.2.0] section is empty"]
    assert "no '## [Unreleased]' section" in changelog.release_errors(READY.replace("## [Unreleased]\n", ""), "0.2.0")[0]
    assert changelog.sections(READY)["0.1.0"].strip() == "- The first release."  # link lines are not entries


@pytest.mark.parametrize("files, messages, ok", [
    (["src/wroom/speech.py"], ["Record by parts"], False),
    (["pyproject.toml"], ["Add a dependency"], False),
    (["src/wroom/speech.py", "CHANGELOG.md"], ["Record by parts"], True),
    (["src/wroom/speech.py"], ["Rename a variable", "", "[no changelog]"], True),
    (["tests/test_speech.py", "README.md", ".github/workflows/ci.yml"], ["Tests and docs"], True),
    ([], [], True),
])
def test_a_change_to_the_package_needs_a_changelog_line(files, messages, ok):
    errors = changelog.range_errors(files, messages)
    assert (errors == []) is ok
    if not ok:
        assert "but not CHANGELOG.md" in errors[0] and "[no changelog]" in errors[0]


def test_the_range_check_reads_git(tmp_path, monkeypatch, capsys):
    import subprocess
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")  # not the developer's settings
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for k, v in {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                 "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.invalid"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()

    def commit(path, message):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(message)
        git("add", "-A")
        git("commit", "-q", "-m", message)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    base = commit("CHANGELOG.md", "start")
    head = commit("src/wroom/x.py", "Change the package")
    assert changelog.main(["range", base, head]) == 1
    assert "src/wroom/x.py but not CHANGELOG.md" in capsys.readouterr().err
    head = commit("CHANGELOG.md", "Say so in the changelog")
    assert changelog.main(["range", base, head]) == 0
    base = head
    head = commit("src/wroom/y.py", "Tidy up\n\n[no changelog]")
    assert changelog.main(["range", base, head]) == 0
    assert changelog.main(["range", "0" * 40, head]) == 0  # a new branch: nothing to compare with


def test_the_workflows_run_the_checks():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'changelog.py range "$BASE" "$HEAD"' in ci and "fetch-depth: 0" in ci
    assert 'changelog.py release "${version}"' in release
