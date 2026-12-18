"""Bible maintenance (the lead updates it, the critic reviews it) and one-shot questions to the critic."""

from __future__ import annotations

from pathlib import Path

from wroom import agents, session
from wroom.config import Config
from wroom.decisions import CANON_NOTE
from wroom.discussion import post_session, rel_path
from wroom.ui import info, show

REVIEW_TOPIC = "Bible review — fix contradictions and gaps"


def update_prompt(cfg: Config, focus: str = "") -> str:
    prompt = f"""You are {cfg.lead_name}, {cfg.lead_role} for this {cfg.type.noun} (folder you are running in).
Read AGENTS.md, BRIEF.md, DECISIONS.md, the files in story/ and every file in bible/.
Task: update the files in bible/ so they accurately reflect EVERY locked decision in DECISIONS.md.
Rules:
- DECISIONS.md is canon. Put each decision in the right bible file(s) and cite its id, e.g. (D-004).
- {CANON_NOTE} Take out or rewrite what the bible says because of them; a superseding
  decision names the one it replaces.
- You may add connective detail that follows naturally, but mark anything not backed by a decision
  with the prefix 'Draft (not locked):' so the showrunner can see it.
- Replace 'TBD' only where you now have content. Keep the existing section structure; add sections if needed.
- Do not change BRIEF.md or DECISIONS.md.
- Append a dated entry to bible/CHANGELOG.md listing what you changed and why (create it if missing)."""
    if focus.strip():
        prompt += f"\nFocus for this pass: {focus.strip()}"
    return prompt + "\nWhen done, print a short list of the files you changed."


def review_prompt(cfg: Config) -> str:
    return f"""You are {cfg.critic_name}, {cfg.critic_role} for this {cfg.type.noun} (folder you are running in).
Read AGENTS.md, BRIEF.md, DECISIONS.md, every file in bible/ and story/. Do NOT edit any files.
{CANON_NOTE}
Review the bible and report, in Markdown:
1. Contradictions — between bible files, or between the bible and DECISIONS.md / BRIEF.md (cite file + section).
2. 'Draft (not locked)' content you think is weak, and why.
3. Gaps that block game design (story ideas with no mechanic, systems with no story reason).
4. Your top 3 recommendations, each tagged 'PROPOSED DECISION:' if it is ready to lock.
5. Questions only the showrunner can answer, tagged 'QUESTION FOR SHOWRUNNER:'."""


def ask_prompt(cfg: Config, question: str) -> str:
    return f"""You are {cfg.critic_name}, {cfg.critic_role} for this {cfg.type.noun} (the folder you are running in).
Read AGENTS.md, BRIEF.md, ROLES.md and DECISIONS.md first, plus any files the question mentions.
{CANON_NOTE}
Do NOT edit any files. Answer directly in Markdown.

{question}"""


def update_bible(cfg: Config, focus: str = "", review: bool = True) -> Path | None:
    """The lead brings bible/ in line with DECISIONS.md (the only call allowed to edit files),
    then, unless review=False, the critic reviews the result. Returns the review session, if any."""
    info(f"→ {cfg.lead_name} is updating the bible …")
    print(agents.ask(cfg, cfg.lead_agent, update_prompt(cfg, focus), edit=True), flush=True)
    if not review:
        return None
    print()
    return review_bible(cfg)


def review_bible(cfg: Config) -> Path:
    """The critic reviews the bible; the report becomes a session you can discuss with `wr resume`."""
    critic = cfg.critic_name
    info(f"→ {critic} is reviewing the bible …")
    report = agents.ask(cfg, cfg.critic_agent, review_prompt(cfg))
    path = session.create_session(cfg.discussion, REVIEW_TOPIC, None, critic, slug="bible-review")
    session.append_turn(path, critic, 1, report)
    show(f"### {critic} — round 1", report)
    post_session(cfg, path)
    print(f"\nSaved: {rel_path(cfg, path)}")
    print(f"Discuss it: wr resume {path.name} 2")
    return path


def ask(cfg: Config, question: str) -> str:
    """A one-shot question to the critic; the answer is returned (and printed by the CLI)."""
    if not question.strip():
        raise ValueError('Usage: wr ask "question"   (or pipe the question in)')
    return agents.ask(cfg, cfg.critic_agent, ask_prompt(cfg, question.strip()))
