"""The writers' room: the lead and the critic take turns on a topic, then the lead writes a synthesis.

The seats are filled by agents from the settings ([roles] lead_agent / critic_agent; by default
Claude leads and Gemini critiques). A speaker is an agent's name, as in the session headings.

The agents only reply; this module writes the session file.
"""

from __future__ import annotations

from pathlib import Path

from wroom import agents, session
from wroom.config import Config
from wroom.decisions import CANON_NOTE
from wroom.ui import info, show

# --- prompts (the fake agents recognise this wording: change both together) --------------------

def common_prompt(rel: str, topic: str, noun: str = "game") -> str:
    return f"""You are taking part in a writers' room for this {noun}, in the folder you are running in.
First read AGENTS.md, BRIEF.md, ROLES.md and DECISIONS.md, then the whole session file {rel}.
{CANON_NOTE}
Also read any files in bible/ or story/ that the topic touches.
The topic of this session is: {topic}
Follow the rules in AGENTS.md. Do NOT create or edit any files — reply with your turn only, in Markdown,
without a heading for yourself (the script adds it)."""


def turn_prompt(cfg: Config, speaker: str, round_no: int, rel: str, topic: str) -> str:
    lead, critic = cfg.lead_name, cfg.critic_name
    if speaker == lead:
        role = (f"You are {lead}, the {cfg.lead_role} (see ROLES.md). It is your turn (round {round_no}). Respond to the latest "
                f"turn from {critic} and any showrunner note; if the session is empty, open it with a concrete proposal.")
    else:
        role = (f"You are {critic}, the {cfg.critic_role} (see ROLES.md). It is your turn (round {round_no}). Challenge, test and build on "
                f"the latest turn from {lead} and any showrunner note; if the session is empty, open it with a "
                "concrete proposal.")
    return common_prompt(rel, topic, cfg.type.noun) + "\n" + role


def synthesis_prompt(cfg: Config, rel: str) -> str:
    return f"""You are the neutral note-taker for the writers' room of this {cfg.type.noun}.
Read AGENTS.md, BRIEF.md, DECISIONS.md and the session file {rel}. Do NOT edit any files.
{CANON_NOTE}
Write a synthesis of the discussion, fair to both {cfg.lead_name} and {cfg.critic_name}, using EXACTLY this format:

**Summary:** 2–4 sentences.

**Proposed decisions** (things both sides converged on; one per line, each self-contained and specific):
- PROPOSED: ...

**Still disputed** (each with both positions in one line):
- ...

**Questions for the showrunner** (only things a human must decide):
- QUESTION: ...

**Suggested next topic:** one line."""


# --- the room ----------------------------------------------------------------------------------

def rel_path(cfg: Config, path: Path) -> str:
    """How the agents (running in the project's folder) and the other files refer to a session."""
    return path.resolve().relative_to(cfg.project_dir.resolve()).as_posix()


def _ask(cfg: Config, speaker: str, prompt: str) -> str:
    return agents.ask(cfg, cfg.agent_for(speaker), prompt)


def discuss(cfg: Config, path: Path, topic: str, first: str, start_round: int, rounds: int) -> None:
    """Alternate turns for `rounds` rounds, numbering from `start_round`; each turn is saved at once."""
    second = cfg.critic_name if first == cfg.lead_name else cfg.lead_name
    rel = rel_path(cfg, path)
    for n in range(start_round, start_round + rounds):
        for speaker in (first, second):
            info(f"→ {speaker}, round {n} …")
            reply = _ask(cfg, speaker, turn_prompt(cfg, speaker, n, rel, topic))
            session.append_turn(path, speaker, n, reply)
            show(f"### {speaker} — round {n}", reply)


def synthesize(cfg: Config, path: Path) -> session.Synthesis:
    """The lead writes the synthesis; its questions go to OPEN_QUESTIONS.md."""
    info(f"→ {cfg.lead_name} is writing the synthesis …")
    text = agents.ask(cfg, cfg.lead_agent, synthesis_prompt(cfg, rel_path(cfg, path)))
    session.append_synthesis(path, text)
    show("## Synthesis", text)
    syn = session.parse_synthesis(text)
    session.append_open_questions(cfg.open_questions_file, rel_path(cfg, path), syn.questions)
    return syn


def run_session(cfg: Config, topic: str, rounds: int = 3, critic_first: bool = False) -> Path:
    """Start a new session. Returns its file; on an agent error the file keeps the finished turns."""
    if not topic.strip():
        raise ValueError('Give a topic, e.g.: wr session "Core premise" 3')
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    first = cfg.critic_name if critic_first else cfg.lead_name
    path = session.create_session(cfg.discussion, topic.strip(), rounds, first)
    info(f"Session: {rel_path(cfg, path)}")
    _run(cfg, path, topic.strip(), first, 1, rounds)
    return path


def resume_session(cfg: Config, path: Path, rounds: int = 2, note: str = "") -> Path:
    """Continue a session: whoever did not speak last goes first, round numbers carry on."""
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    rel = rel_path(cfg, path)  # check the file is in this project before writing anything
    text = path.read_text(encoding="utf-8")
    topic = session.topic(text) or path.stem
    plan = session.resume_plan(text, cfg.lead_name, cfg.critic_name)
    session.append_continuation(path, note)
    info(f"Resuming {rel}: {plan.first} opens round {plan.next_round}")
    _run(cfg, path, topic, plan.first, plan.next_round, rounds)
    return path


def _run(cfg: Config, path: Path, topic: str, first: str, start_round: int, rounds: int) -> None:
    try:
        discuss(cfg, path, topic, first, start_round, rounds)
        synthesize(cfg, path)
    except agents.AgentError:
        info(f"The session so far is saved in {rel_path(cfg, path)}; continue it with: wr resume {path.name}")
        raise
    post_session(cfg, path)
    print_next_steps(cfg, path)


def print_next_steps(cfg: Config, path: Path) -> None:
    print(f"\nSaved: {rel_path(cfg, path)}")
    for lang in cfg.translations:
        copy = session.translation_path(path, lang.code)
        if copy.exists():
            print(f"{lang.name}: {rel_path(cfg, copy)}")
    clips = cfg.audio / path.stem
    if clips.is_dir():
        for folder in sorted(f for f in clips.iterdir() if f.is_dir()):
            print(f"Audio: {rel_path(cfg, folder)}/ (play in order, or in the web UI)")
    print(f"Next:  wr approve {path.name}      (lock proposed decisions into DECISIONS.md)")
    print(f'  or:  wr resume {path.name} 2 "your answer or direction"')


# --- after a session ---------------------------------------------------------------------------

def post_session(cfg: Config, path: Path) -> None:
    """Translate the new parts, then record their audio (the summary first). Failures here never
    fail the session."""
    from wroom import speech, translate
    from wroom.languages import SOURCE

    langs: tuple[str, ...] = (SOURCE,)
    if cfg.auto_translate:
        for lang in cfg.translations:
            try:
                translate.translate_session(cfg, path, lang)
                langs += (lang.code,)
            except Exception as e:  # noqa: BLE001 — by contract nothing here may fail the session
                info(f"  ({lang.name} translation failed: {e} — run later: wr translate {path.name} --lang {lang.code})")
    if not cfg.auto_audio:
        return
    try:
        speech.listen(cfg, path, langs, cfg.tts_engine)
    except Exception as e:  # noqa: BLE001
        info(f"  (audio failed: {e} — run later: wr listen {path.name})")
