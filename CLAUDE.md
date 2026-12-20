# Developing the writers'-room tooling

This repo holds two things:

- **The code** (repo root): the `wroom` Python package and its `wr` CLI, which runs a
  "writers' room" where two AI agents (by default `claude -p` and Gemini via `agy -p`; also `codex exec`) discuss a story,
  and a web UI for it. You are working on this code. It is installed as a tool: `wr init` makes any
  folder a **home** (`wroom.toml`), `wr new` adds a **project** (`projects/<slug>/`, made from
  `src/wroom/templates/project/`). The room's agents run with cwd = the project's folder and
  follow its `AGENTS.md`. Those rules are for them, not for you.
- **Not here:** the showrunner's stories. They live in their own writers' room,
  never in this repo. `CHANGELOG.md` records what changed; the README's last section how to release.

The tests pin the behaviour the showrunner relies on (session format, decision numbering, the
agents' command lines, the web UI's API): change behaviour on purpose, with its test, never by accident.

## Rules

- Don't edit files in a real room unless asked: it is the
  showrunner's creative work. Tests use their own copy of `tests/data/lantern-coast/` (via the
  `project_dir` fixture).
- Never call the real `claude` / `agy` / `codex` from tests. Use the `fake_agents` fixture
  (`tests/fakes/`), which sets `CLAUDE_BIN` / `AGY_BIN` / `CODEX_BIN`.
- Tests must never touch a real room. Run commands through the `run_wr`
  fixture (it sets `WR_HOME` / `WR_PROJECT` to a temp home with the sample imported as `lantern-coast`);
  an autouse fixture runs every test from a temp folder and points the agent binaries at names
  that don't exist. A relative path in a test once resolved
  to the real session file and appended to it, so keep both guards.
- Every agent call must run in the project's folder and pass
  `--settings '{"claudeMdExcludes":[...]}'` listing every CLAUDE.md above it
  (`Config.outside_claude_md`): Claude Code also loads `CLAUDE.md` from parent folders, and this
  file, the home's or any other must never reach the room's agents. (A project's
  `.claude/settings.json` does the same for interactive use, by the home's folder name.)
- Tests that run git make the temp home a repository and set `GIT_CONFIG_GLOBAL=/dev/null` and
  an identity (see `tests/test_gitcommit.py`): never the developer's git settings or this repo.
- After the first release, changing the layout of a home or project (files, project.toml keys) means
  bumping `FORMAT` in `home.py` with a step in `upgrade.py` and its test: existing rooms must keep
  working. Until then, layout changes stay in format 1.
- A change users can notice (behaviour, commands, options, the web UI, files in a home or project)
  adds a line under `## [Unreleased]` in `CHANGELOG.md`, in the same change. Tests, CI, docs and
  refactors don't. CI fails a change to `src/` or `pyproject.toml` without one, unless a commit
  message says `[no changelog]` (`.github/scripts/changelog.py`).
- A release changes the version in `pyproject.toml` and `__init__.py` and moves the `[Unreleased]`
  entries into a new `## [X.Y.Z] - <date>` section, leaving `[Unreleased]` empty
  (`tests/test_release.py`; the release workflow checks both); the user tags and pushes it.
- The README's command reference is generated from the CLI: after changing a command or option,
  run `WR_UPDATE_README=1 uv run pytest tests/test_readme.py` (the test fails until you do).
- The session-file markers (`### Claude — round N`, `## Synthesis`, `PROPOSED:`, `QUESTION:`,
  `PROPOSED DECISION:`, `QUESTION FOR SHOWRUNNER:`) are parsed by other tools: never change them.

## Commands

- Python is 3.12 via uv. The Mac's system `python3` is 3.9: never use it for the package.
- `uv run pytest`: run the tests.
- `uv run wr <command>`: run the CLI (`uv run wr --help` lists the commands). `uv run wr webui` serves the web UI.
- `uv add <pkg>` / `uv add --dev <pkg>`: add dependencies.

## Layout

- `src/wroom/`: the package. `cli.py` is the entry point; `config.py` holds every path and
  setting, finds the home and the project, and layers the settings (defaults, `wroom.toml`,
  `project.toml`, environment); `home.py` creates homes and projects; `languages.py` knows the
  translation languages (Turkish keeps its own translation prompt and spoken labels); `agents.py` calls `claude` / `agy` / `codex` (pty workaround, output cleanup, timeouts);
  `session.py` reads and writes session files; `discussion.py` runs a discussion (`wr session`, `wr resume`); `decisions.py` (lock, revoke, supersede), `questions.py` (OPEN_QUESTIONS.md), `brief.py` (BRIEF.md as a form) and `project_types.py`
  (`templates/types/<type>.toml`: the brief's sections and topic plan per project type), `dashboard.py` (`wr next`), `joblog.py` (the web UI's job logs and history in `<home>/.logs/`), `doctor.py` (`wr doctor`), `export.py` + `mdhtml.py` (`wr export`: Markdown, HTML, EPUB, with a small Markdown converter of our own; PDF via pandoc), `gitcommit.py` (the opt-in `[git] commit`), `upgrade.py` (home/project formats, `wr upgrade`),
  `bible.py`, `translate.py`, `speech.py`, `tts_setup.py` back the other commands; `ui.py` has
  their shared terminal output (progress on stderr, content on stdout).
- `tests/`: pytest. `conftest.py` has the fixtures (`home`, and `project_dir` = the sample project's
  folder in it), `tests/fakes/` has the fake agent CLIs, `tests/data/lantern-coast/` has the sample project
  folder with an invented session (imported into each test's home).
- `src/wroom/webui/`: the web UI (`server.py`; `auth.py`: the login), a Starlette app served by uvicorn, one server for every project of a home
  (`/api/projects/<slug>/…`); the job runs one at a time across the home, the rest queue; `static/` holds `index.html`
  and `vendor/marked.umd.js`. The shared `Job` lives on the event loop and is not thread-safe: touch it
  from tests only through `on_loop()` (see `tests/test_webui.py`). Jobs stay `wr …` subprocesses so
  Stop can kill their process group. Tests run the server on a free port in a thread
  (`make_server(cfg, "127.0.0.1", 0)`); never call `main(["webui"])` in a test.
- `.tts/` (Piper voices), `.logs/` (job logs), `exports/` and `.webui-auth` (the web UI's login, hashed) live at a home's root and
  are not committed. `wr doctor --live` sends real prompts: in tests, only with the fakes. Tests pass their own `Account` to `make_server` (or `NO_ACCOUNT` for setup mode, which saves into the temp home);
  never write the real `.webui-auth`.
