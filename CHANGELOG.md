# Changelog

All notable changes to `wroom`. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/) (before 1.0, a minor version may change
behaviour). Each release's section is also its GitHub release notes.

## [Unreleased]

## [0.1.0] - 2026-12-18

The first release.

### Added
- **Install:** `uv tool install wroom` installs the command as both `wr` and `wroom`.
- **Homes and projects:** `wr init` makes any folder a writers' room; `wr new` adds a project (one
  story) in `projects/<slug>/`; `wr import` copies an existing project folder in; `wr projects` lists them.
- **Sessions:** `wr session "topic" N` runs a discussion between two agent CLIs (Claude Code, Gemini via
  agy, or Codex) with a synthesis at the end; `wr resume` continues a session with a showrunner note.
  Agents run inside the project's folder and never see a CLAUDE.md from above it.
- **Canon:** `wr approve` locks proposals into DECISIONS.md; `wr decisions revoke|supersede` keep the
  history visible; `wr questions` answers or dismisses the open questions from each synthesis.
- **The bible:** `wr bible` writes locked decisions into `bible/`, then the critic reviews it;
  `wr review`, `wr ask`.
- **The guided flow:** project types (`game`) with a brief form and a topic plan; `wr next` (and the
  web UI's overview) suggests the next step.
- **Translation and audio:** sessions translated into the project's languages; audio with edge-tts
  (online) or Piper (offline), `wr listen`, `wr setup-tts`, `wr compare-voices`.
- **Web UI:** `wr webui`, one server for every project, with a login (HTTP Basic, scrypt-hashed),
  a job queue, live output, the brief form, decisions, open questions, job history and export.
- **Running it for real:** job logs on disk (`wr jobs`), `wr doctor`, `wr export` (Markdown,
  print-ready HTML, EPUB; PDF with pandoc), opt-in git commits (`[git] commit`), and `wr upgrade`
  for home and project formats to come (this release writes format 1).

[Unreleased]: https://github.com/molcay/wroom/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/molcay/wroom/releases/tag/v0.1.0
