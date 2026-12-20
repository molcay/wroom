# Writers' room

Two AI agents discuss your story in turns, by default Claude (Claude Code) and Gemini (Antigravity
CLI), or Codex; you approve what becomes canon; the lead (Claude) turns canon into the bible; the
critic (Gemini) checks it.

`wroom` is a tool you install once. Any folder can then be a **writers' room** holding any
number of **projects**, one per story:

```
my-stories/                    ← `wr init` made this a writers' room
├── wroom.toml                 ← marks the room; settings for every project
├── README.md, .gitignore      ← written by `wr init`
├── projects/
│   └── the-lantern-coast/     ← `wr new "The Lantern Coast"` made this; the AIs work in here
│       ├── project.toml       ← the project's name and settings (roles, languages, audio)
│       ├── BRIEF.md           ← YOUR vision. Fill this in first.
│       ├── ROLES.md           ← who does what (the lead writes and edits, the critic critiques)
│       ├── AGENTS.md          ← shared rules both AIs follow (CLAUDE.md / GEMINI.md just point here)
│       ├── DECISIONS.md       ← canon. Only approved decisions go here.
│       ├── OPEN_QUESTIONS.md  ← questions the AIs need you to answer (collected automatically)
│       ├── glossary-tr.md     ← how names and terms are translated (one per language, if any)
│       ├── discussion/        ← one file per session (the actual AI-to-AI conversation), audio/
│       ├── story/             ← long-form story drafts
│       ├── bible/             ← the bible (00-overview … 10-glossary, CHANGELOG)
│       └── .claude/           ← the /ask-critic command and settings for Claude Code
├── .webui-auth                ← the web UI's login (not committed)
├── .logs/                     ← the web UI's job logs and history (not committed)
├── exports/                   ← what `wr export` writes (not committed)
└── .tts/                      ← offline speech voices (not committed)
```

The agents run inside their project's folder and never see anything above it: no CLAUDE.md from
the room or any folder around it reaches them.

## Install

1. Install [uv](https://docs.astral.sh/uv/) (`brew install uv`), then the tool. It brings
   Python 3.12 and the dependencies (including both speech engines):
   ```bash
   uv tool install wroom                # from PyPI
   wr --help
   wr doctor                            # checks the agent CLIs, speech engines and more
   ```
   `uv tool upgrade wroom` updates it; afterwards, `wr upgrade` brings an older writers' room
   up to the new format (wr says when that is needed). From a checkout of this repo instead:
   `uv tool install --editable <path to the checkout>` (changes to the checkout apply at once).
   The command is installed twice, as `wr` and as `wroom`: use whichever you like.
2. Make sure the agent CLIs work in a terminal and are signed in:
   ```bash
   claude -p "say hi"
   agy                # sign in interactively once, then quit
   agy -p "say hi"
   ```

## Start a writers' room and a project

```bash
mkdir ~/my-stories && cd ~/my-stories
wr init                       # makes this folder a writers' room (git init it too, if you like)
wr new "The Lantern Coast"      # creates projects/the-lantern-coast/
```

Then fill in `projects/the-lantern-coast/BRIEF.md`. The better the brief, the better the room.

Sessions are written in English. To also get every session translated (and read aloud) in other
languages, name them: `wr new "The Lantern Coast" --translate tr` (or `--translate tr,de`). Each
gets a glossary file to steer the translation. You can change the list later in `project.toml`.

Who sits in the room: by default Claude is the **lead** (writes, edits the bible, sums up) and
Gemini the **critic** (critiques, reviews the bible, answers `wr ask`). Any two of Claude, Gemini
(agy) and Codex (`codex exec`) can sit, as long as the lead can edit files (Claude or Codex):
`wr new "The Lantern Coast" --lead codex --critic claude`, or later `[roles] lead_agent` /
`critic_agent` in `project.toml`. The examples below use the defaults. `--type` picks the kind of
project, which sets the brief's sections and the topic plan (only `game` so far).

Every command works on one project. `wr` picks it from `-p <name>` (the folder name in
`projects/`), else `WR_PROJECT`, else the project folder you are in, else the only project.
`wr projects` lists them.

Already have a project folder (from another writers' room, say)? Copy it in as a project:
`wr import path/to/workspace --name "The Lantern Coast"`. The original is left as it is; the
languages it already has translations or glossaries for become the project's languages.

## The loop

```bash
# inside projects/the-lantern-coast/, or add -p the-lantern-coast to each command

# 1. Discuss a topic (lead and critic alternate; 3 rounds = 6 turns, then a synthesis)
wr session "Core premise: what is the central conflict?" 3

# 2. Steer it: answer their questions / give direction, and continue ("latest" = newest session)
wr resume latest 2 "Darker tone. No chosen-one story."

# 3. Lock what you like into DECISIONS.md (y / e=edit / n / q for each proposal)
wr approve

# 4. The lead writes the decisions into bible/, then the critic reviews it for contradictions
wr bible

# 5. If the review found problems, discuss them
wr resume <date>-bible-review.md 2
```

Session files can be named as `name.md`, `discussion/name.md` or `latest`.

After every session (and every bible review), `wr` also, automatically:
- translates it into the project's languages → `discussion/<session>.<lang>.md`, e.g. `.tr.md`
  (following `glossary-<lang>.md`)
- records audio in English and each of those languages, one clip per part (the opening, each turn,
  each synthesis, each continuation) → `discussion/audio/<session>/<lang>.<engine>/`, the last
  synthesis first

Both work part by part, and a session only grows at its end: after `wr resume`, only the new parts
are translated and recorded. The parts already translated stay word for word the same (each part's
translation is kept in `discussion/.translated/`; edits you make to a `.tr.md` are kept too), and so
do their clips. `wr translate --fresh` translates everything again, e.g. after changing the glossary.

A failure in these extra steps never fails the session; rerun them with `wr translate` / `wr listen`.

### Audio: two speech engines

| Engine | Sound | Needs | Files |
|---|---|---|---|
| `edge` | Most natural (Microsoft neural voices) | internet, no account | `.mp3` |
| `piper` | Natural, a bit flatter; fully offline | the voice files (below) | `.m4a` (`.wav` without macOS's `afconvert`) |

Both come with `wr`. Piper needs its voices downloaded once (~120 MB, resumable):
`wr setup-tts` (it then says a test sentence with each engine).

```bash
wr compare-voices                  # same ~150 words with every engine, in every language, plays them in turn
wr compare-voices --lang tr        # one language only
wr listen --summary --play         # summaries with the best available engine (edge > piper)
wr listen --engine piper           # full discussion with one specific engine
wr listen --lang en --play --from 9  # play from part 9 on (the clips are numbered)
SPEED=1.3 wr listen --summary      # faster (default 1.15; 1.0 = normal)
```

Each clip's name carries a key of its text, voice and speed: a clip is only recorded again when one
of those changes, and clips of parts that are gone are removed. `playlist.json` in each folder lists
the parts in order; the web UI plays them one after another.

Once you've picked a favourite, make it the default with `engine = "edge"` (or `"piper"`) under
`[audio]` in `wroom.toml` (every project) or a project's `project.toml`. Voices are set
there too: see Settings.

Other commands (`wr --help` lists them all; `wr <command> --help` for details):

| Command | What it does |
|---|---|
| `wr session --critic-first "topic" 2` | The critic (Gemini) opens the discussion instead of the lead |
| `wr ask "question"` | One quick question to the critic |
| `wr bible "only characters"` | Focused bible update |
| `wr bible --no-review` | Update without the critic's review |
| `wr review` | The critic reviews the bible on its own |
| `wr listen --summary --lang tr --play` | Listen to the Turkish summary of the latest session right now |
| `wr listen <file>.md` | Make the missing audio for any session (every language) |
| `wr translate <file>.md [--lang tr] [--fresh]` | Translate the new parts (or, with `--fresh`, everything again) |
| `wr setup-tts` | Download the Piper voices the project's languages need, and check both engines |
| `wr projects` | List the projects, with their sessions and decisions |
| `wr export` | The project as one document in `exports/<project>/`: Markdown, print-ready HTML (print it → Save as PDF) and EPUB. `--format epub`, `--parts brief,bible,story,decisions`, `-o folder`; `--format pdf` needs pandoc |
| `wr upgrade` (`--dry-run`) | Bring the room and its projects up to this version's format (wr says when that is needed) |
| `wr doctor` (`--live`) | Check the room, each project's settings, the agent CLIs, speech and the web UI login; `--live` also sends each agent one short prompt to show it is signed in |
| `wr jobs` (`-p name`) / `wr jobs --log 1` | The web UI's finished jobs, newest first / the output of one of them |
| `wr next` | Where the project stands and the next step: brief, proposals, questions, bible, next topic |
| `wr decisions` (`--all`) | The decisions in force (and the revoked and superseded ones) |
| `wr decisions revoke D-004` | Revoke a decision: it stays in DECISIONS.md, struck through, and is no longer canon |
| `wr decisions supersede D-004 "new text"` | Replace a decision with a new one (D-009, noting it supersedes D-004) |
| `wr questions` (`--all`) | The open questions from every session's synthesis, numbered |
| `wr questions answer 3 "text"` / `wr questions dismiss 3` | Record an answer in OPEN_QUESTIONS.md, or drop the question |
| In Claude Code, inside a project: `/ask-critic critique story/act-1.md` | Claude asks the critic (Gemini by default), shows the answer, and replies |

## Web UI (start, follow, read, listen and answer from a browser)

```bash
wr webui                     # every project in the room; -p the-lantern-coast opens that one first
```

The first time, there is no login yet: open `http://localhost:8787/` **on this Mac** and create
the account there (username and password, saved hashed in `.webui-auth`). Other devices are
refused until it exists. Or set it in the terminal beforehand: `wr webui --set-password`.

It prints the addresses: one for this Mac, one for other devices on your local network (phone,
tablet, another laptop), e.g. `http://192.168.1.20:8787/`. The browser asks for the username and
password once. Every browser sees the same thing: the running job, the jobs waiting after it,
its live output, and the sessions.

- **Overview:** with no session open, the project's state and the next step, with a button for
  it, and the topic plan.
- **Projects:** switch between them at the top. **New project** asks for the name, the
  translation languages and (optionally) which agents sit in the room, then opens the brief to
  fill in. **Edit brief** changes it later: a form with a box per section, or **Advanced** for
  BRIEF.md itself. The form writes into BRIEF.md and changes only the sections you changed;
  sections you added yourself are kept (and shown at the end of the form).
- **New session:** topic + rounds → Start. One job runs at a time across all projects; a job
  started meanwhile waits its turn (**Cancel** takes it out of the queue).
- **Summary & answers:** proposed decisions with **Lock** (writes to DECISIONS.md), questions with
  answer boxes, and **Send answers & continue** (resumes the session with your answers).
- **Decisions:** everything locked, with **Revoke** and **Supersede…** (the entry stays in
  DECISIONS.md, struck through; run **Update bible** afterwards so the bible follows).
- **Open questions:** every unanswered question from the sessions' summaries, by session. Save an
  answer, dismiss a question, or **Answer & continue** to give the answers to the room in that session.
  Answers sent from a session's summary are recorded in OPEN_QUESTIONS.md too.
- **Full discussion** in English or any of the project's languages, with the audio player above it
  (speed 1×–1.5×): the session's parts are listed under it; click one to jump there, and the next
  starts when one ends. The browser remembers where you stopped in each session and language, and
  marks the parts you haven't heard yet as **new** (after a resume, the new turns).
- **Make audio / Translate / Update bible / Stop** buttons run the same `wr` commands as the terminal.
  Stop ends the running job; the next waiting one then starts.
- **Export:** tick the parts (brief, bible, story, decisions), then **Print / PDF** (opens a
  print-ready page: print it and choose Save as PDF), **EPUB** or **Markdown** (downloads).
- **History** (top right): the finished jobs, this project's or every project's, with how they
  ended and their full output. The output is kept on disk in `.logs/` (the newest 200 jobs), so
  it survives a reload or a restart.

Notes:
- The first time, macOS may ask whether Python may accept incoming connections: choose **Allow**
  (needed for other devices; not needed on this Mac itself).
- Keep the Mac awake while a session runs. Closing the browser doesn't stop a job.
- Change the port: `wr webui --port 9000`. This Mac only: `wr webui --host 127.0.0.1`
  (or set `WEBUI_PORT` / `WEBUI_HOST`).
- To change the login (and so lock out every device): run `wr webui --set-password` again,
  then restart the server.
- After 10 wrong logins in 5 minutes, that device is refused for a while.
- It's plain HTTP: fine on your home network, but don't open the port to the internet.

## Suggested topic order

The project type holds a topic plan (for a game: core premise, protagonist, world, gameplay loop,
factions, act structure, endings, regions, art and audio). `wr next`, and the web UI's overview,
tick off the topics your sessions have covered and suggest the next one, unless the last
session's synthesis suggested a topic of its own. Something more pressing comes first: an
unfinished brief, proposals waiting to be locked, open questions, or a bible older than the decisions.

Keep sessions to one topic and 2–4 rounds. Longer, and they start repeating each other.

## Command reference

<!-- command reference: generated by tests/test_readme.py -->
Every command and option (`wr <command> --help` says the same). `-p NAME` / `--project NAME`
picks the project, as described above; `wr --version` prints the version.

**`wr init [folder]`**: make a folder a writers' room (default: this folder)

- `folder`: the folder to make a writers' room (default: this one)

**`wr new [--slug SLUG] [--translate LANG] [--lead LEAD] [--critic CRITIC] [--type TYPE] name`**: start a new project in projects/

- `name`: the story's name, e.g. "The Lantern Coast"
- `--slug`: its folder name (default: made from the name)
- `--translate` `LANG`: also translate every session into this language, e.g. --translate tr (repeat it, or give a list: tr,de; default: English only)
- `--lead`: the agent that writes and edits the bible: claude (default) or codex
- `--critic`: the agent that critiques: gemini (default), claude or codex
- `--type`: what kind of story; it chooses the brief's sections (only: game)

**`wr import [--name NAME] [--slug SLUG] folder`**: copy an existing project folder (e.g. from another writers' room) in as a project

- `folder`: the project folder to copy in (it is left untouched)
- `--name`: the project's name (default: the folder's name)
- `--slug`: its folder name in projects/ (default: made from the name)

**`wr projects`**: list the projects in this writers' room

**`wr upgrade [--dry-run]`**: bring this writers' room and its projects up to the current format

- `--dry-run`: only say what would change

**`wr doctor [--live]`**: check the home, the projects, the agent CLIs, speech and the web UI login

- `--live`: also send each agent in use one short prompt (shows it is signed in)

**`wr jobs [-p NAME] [-n N] [--log N]`**: the web UI's finished jobs, newest first, or one job's output

- `-n`: how many to list (default 20)
- `--log` `N`: print the output of job N (as listed; 1 = newest)

**`wr session [-p NAME] [--critic-first] topic [rounds]`**: start a new discussion session

- `topic`: what to discuss, e.g. "Core premise and central conflict"
- `rounds`: rounds; each is one turn per agent (default 3)
- `--critic-first`: let the critic (Gemini by default) open the discussion

**`wr resume [-p NAME] file [rounds] [note]`**: continue a session, optionally with a showrunner note

- `file`: session file: name.md, discussion/name.md, or 'latest'
- `rounds`: more rounds (default 2)
- `note`: your answer or direction, shown to both agents

**`wr approve [-p NAME] [file]`**: lock proposed decisions from a session into DECISIONS.md

- `file`: session file (default: newest)

**`wr next [-p NAME]`**: where the project stands, and the next step to take

**`wr decisions [-p NAME] [--all] [{list,revoke,supersede}] [id] [text]`**: list decisions, or revoke or supersede one

- `action`: (one of: list, revoke, supersede)
- `id`: the decision, e.g. D-004
- `text`: supersede: the new decision's text
- `--all`: list revoked and superseded ones too

**`wr questions [-p NAME] [--all] [{list,answer,dismiss}] [id] [text]`**: list the open questions, or answer or dismiss one

- `action`: (one of: list, answer, dismiss)
- `id`: the question's number, as listed
- `text`: answer: your answer (default: read from stdin)
- `--all`: list answered and dismissed ones too

**`wr bible [-p NAME] [--no-review] [focus]`**: the lead updates bible/ from DECISIONS.md, then the critic reviews it

- `focus`: only this part of the bible, e.g. "only characters"
- `--no-review`: skip the critic's review afterwards

**`wr review [-p NAME]`**: the critic reviews the bible and writes a report session

**`wr ask [-p NAME] [question]`**: one-shot question to the critic (reads stdin if no question given)

- `question`: the question (default: read from stdin)

**`wr translate [-p NAME] [--lang LANG] [--fresh] [file]`**: translate a session into the project's languages (<name>.<lang>.md)

- `file`: default: newest session
- `--lang`: only this language (default: every language in project.toml)
- `--fresh`: translate every part again (default: only the parts not translated yet)

**`wr export [-p NAME] [--format FMT] [--parts PARTS] [-o FOLDER] [--include-empty]`**: the project as one document: Markdown, print-ready HTML, EPUB (PDF with pandoc)

- `--format` `FMT`: md, html, epub, pdf or all (comma-separated or repeated; default md,html,epub; all leaves out pdf unless named)
- `--parts`: what goes in, in this order: brief, bible, story, decisions (default bible,story,decisions)
- `-o`, `--output` `FOLDER`: where to write (default: exports/<project>/ in the room)
- `--include-empty`: keep bible chapters that are still entirely TBD

**`wr listen [-p NAME] [--lang LANG] [--engine {auto,edge,piper,all}] [--summary] [--sample] [--play] [--from N] [file]`**: turn a session into audio, a clip per turn (only the new ones)

- `file`: default: newest session
- `--lang`: en, one of the project's languages, or all (default)
- `--engine`: (one of: auto, edge, piper, all)
- `--summary`: only the final synthesis
- `--sample`: only the first ~150 words
- `--play`: play what was made
- `--from` `N`: with --play: start at part N (the clips' numbers)

**`wr compare-voices [-p NAME] [--lang LANG] [file]`**: same short passage with every engine, then play

- `file`: default: newest session
- `--lang`: en, one of the project's languages, or all (default)

**`wr setup-tts [-p NAME] [--no-check] [voices ...]`**: download Piper voices (resumable) and check both engines

- `voices`: Piper voice names (default: the project's languages' voices)
- `--no-check`: skip the test sentence with each engine

**`wr webui [-p NAME] [--host HOST] [--port PORT] [--set-password]`**: serve the web UI for every project in this writers' room

- `--host`: address to bind (default: WEBUI_HOST or 0.0.0.0)
- `--port`: port (default: WEBUI_PORT or 8787)
- `--set-password`: set the web UI's username and password (asked for, then saved hashed in .webui-auth)
<!-- end of command reference -->

## Settings

Settings live in two files, each overriding the one before, and environment variables override both:

1. `wroom.toml` at the room's root: for every project (and the web UI's address).
2. `projects/<name>/project.toml`: for that project. `wr new` writes one listing every setting,
   commented out with its default.

```toml
[roles]                   # who sits in each seat, and the titles they get; ROLES.md describes the roles
lead_agent = "claude"     # writes, edits the bible, sums up: claude or codex
critic_agent = "gemini"   # critiques, reviews the bible: claude, gemini or codex
lead = "Lead Writer & Bible Editor"
critic = "Critic & Systems Designer"

[translation]
languages = ["tr"]        # each session is also translated into these; [] for none
auto = true               # translate after every session
translator = "claude"     # or "gemini" or "codex" (spreads usage)
[translation.names]       # a name for a language wroom doesn't know
tlh = "Klingon"

[audio]
auto = true               # record audio after every session
engine = "auto"           # auto (edge, falling back to piper), edge or piper
speed = 1.15              # 1.0 = normal
[audio.voices.tr]         # per language; `wr setup-tts` downloads the Piper ones
edge = "tr-TR-AhmetNeural"
piper = "tr_TR-dfki-medium"

[agents]
claude_model = ""         # e.g. "opus"; empty: each CLI's own default
gemini_model = ""         # see `agy models`
codex_model = ""
gemini_mode = "auto"      # how agy is called headlessly: auto, pty, plain or bridge (see Troubleshooting)
timeout = 600             # seconds to wait for one reply

[git]
commit = "off"            # off; session: commit the project after each session, bible update or
                          # translation; decision: also after each decision, answer or brief change

[webui]                   # wroom.toml only
host = "0.0.0.0"          # 127.0.0.1: this computer only
port = 8787
```

`[git] commit` needs the room to be a git repository (`git init` in its folder). Each commit holds
that project's folder only (anything else you have staged stays staged), with a message such as
`lantern-coast: D-012 locked`; wr never pushes. Audio, job logs and exports are in `.gitignore`.

A typo is refused with the file and setting named, rather than silently ignored. Languages
wroom knows by name (with default edge voices): Turkish, German, French, Spanish, Italian,
Portuguese, Dutch, Polish, Russian, Ukrainian, Azerbaijani, Kazakh, Uzbek, Arabic, Japanese, Korean
and Chinese. Default Piper voices exist for English, Turkish, German, French and Spanish; for the
others, set one under `[audio.voices.<code>]`. Turkish has its own translation rules; the others
share general ones.

Environment variables, for a single run or your shell:

| Variable | Overrides | Example |
|---|---|---|
| `CLAUDE_MODEL`, `GEMINI_MODEL`, `CODEX_MODEL`, `GEMINI_MODE`, `AGENT_TIMEOUT` | `[agents]` | `CLAUDE_MODEL=opus wr session "Endings" 2` |
| `AUTO_TRANSLATE`, `TRANSLATOR` | `[translation] auto`, `translator` | `AUTO_TRANSLATE=0` |
| `AUTO_AUDIO`, `TTS_ENGINE`, `SPEED` | `[audio] auto`, `engine`, `speed` | `SPEED=1.3 wr listen --summary` |
| `EDGE_VOICE_EN`, `EDGE_VOICE_TR`, `PIPER_VOICE_EN`, `PIPER_VOICE_TR` | `[audio.voices.en/tr]` | `EDGE_VOICE_TR=tr-TR-AhmetNeural` |
| `WEBUI_HOST`, `WEBUI_PORT` | `[webui]` | `WEBUI_PORT=9000` |
| `WR_GIT_COMMIT` | `[git] commit` | `WR_GIT_COMMIT=off wr session "Endings" 2` |
| `CLAUDE_BIN`, `AGY_BIN`, `AGY_BRIDGE_BIN`, `CODEX_BIN`, `PANDOC_BIN` | (only here) | if the commands aren't on your PATH |
| `WR_PROJECT` | (only here) | the project, instead of `-p` |
| `WR_HOME` | (only here) | the writers' room, if you are not inside it |

## Troubleshooting

Start with `wr doctor`: it says what is missing and how to fix it.

- **Gemini returns nothing.** `agy -p` has a known bug where it prints nothing when its output
  is captured by another program. `wr` works around it by running agy inside a pseudo-terminal,
  then falls back to plain `agy -p`. If that still fails:
  `pipx install agy-headless-bridge` then run with `GEMINI_MODE=bridge`.
- **Claude asks for permission / can't read files.** The agents always run inside the project's
  folder, wherever you start `wr` from. Discussion turns are read-only; only `wr bible` lets Claude
  edit (inside the project).
- **"No writers' room here".** Run `wr` inside the room (or one of its projects), set `WR_HOME`,
  or create one with `wr init`.
- **"Which project?".** The room has several: add `-p <name>` or `cd` into the project.
- **Turns feel samey.** Sharpen the project's `ROLES.md`, or add a hard constraint to the brief.

## Developing the tool

This repo holds the `wroom` package (`src/wroom/`) and its tests.
`uv run pytest` runs the tests; `uv run wr …` runs the checkout without installing it.
New projects are made from
`src/wroom/templates/project/` (`_claude/` there becomes `.claude/`); glossaries from
`templates/glossaries/` (`<code>.md`, else `generic.md`).

CI (`.github/workflows/ci.yml`) runs the tests on macOS and Linux with Python 3.12 and 3.13, and
installs the built wheel once. It also checks that every change to `src/` or `pyproject.toml` comes
with a line under `## [Unreleased]` in `CHANGELOG.md`; for a change users can't notice (a refactor,
a typo), put `[no changelog]` in the commit message instead. To release:

1. Move the `[Unreleased]` notes in `CHANGELOG.md` under a new `## [X.Y.Z] - <date>` section
   (leave `## [Unreleased]` there, empty), and set the same version in `pyproject.toml` and
   `src/wroom/__init__.py` (`tests/test_release.py` checks they agree).
2. If the home or project layout changed since the last release: bump `FORMAT` in `home.py` and
   add the step to `upgrade.py`.
3. Commit, push, then `git tag vX.Y.Z && git push --tags`. `.github/workflows/release.yml` checks
   that the version's section has entries and `[Unreleased]` is empty (`.github/scripts/changelog.py`),
   then tests, builds, publishes to PyPI (trusted publishing) and makes the GitHub release with the
   changelog section.

Once, before the first release: on pypi.org, add a pending publisher for `wroom` (repository
`molcay/wroom`, workflow `release.yml`, environment `pypi`); in the repository's settings, create
the environment `pypi`.
