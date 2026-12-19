"""Translating a session into the project's languages, glossary-driven, part by part.

The result is `<name>.<code>.md` next to the English file. The English markers the tools parse
(PROPOSED:, QUESTION:, …) stay untranslated. Turkish keeps the rules of the first version
('## Synthesis' becomes '## Özet'); in every other language '## Synthesis' stays as it is.

A session only grows at its end, so it is translated by parts (`session.split_parts`: each turn,
synthesis and continuation). Each part's translation is kept in
`discussion/.translated/<name>.<code>.json`, under the key of its English text: after a resume only
the new parts go to the translator, and the parts already translated (and their audio) stay word for
word the same. A copy made before parts were kept is taken over by matching its parts to the English
ones; hand edits to the copy are kept as long as its parts still line up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from wroom import agents, session
from wroom.config import Config, ConfigError
from wroom.languages import Language
from wroom.ui import info

english_source = session.english_source  # kept here too: the CLI and speech import it from here


PARTS_RULE = ("- The file is cut into parts, each starting with a line like '<!-- part 3 -->'. Copy every such "
              "line exactly as it is, each before its own part, and translate the text under it.")


def _context_rule(context: tuple[str, str] | None) -> str:
    if not context:
        return ""
    session_rel, copy_rel = context
    return (f"\n- These parts continue the session {session_rel}; its earlier parts are already translated in "
            f"{copy_rel}. Read that first and use the same translations for names and terms.")


def _turkish_prompt(rel: str, context: tuple[str, str] | None = None) -> str:
    return f"""Read the file {rel} (in the folder you are running in) and translate ALL of it into natural, fluent Turkish.
Rules:
- Output ONLY the translated Markdown — no preface, no notes, no code fences around it.
{PARTS_RULE}{_context_rule(context)}
- Translate everything; do not summarise, shorten or skip anything.
- Keep the Markdown structure (headings, lists, bold) exactly.
- Translate the heading '## Synthesis' as '## Özet', 'round' in headings as 'tur' (e.g. '### Claude — 1. tur').
- Keep these markers in English so the scripts can find them: 'PROPOSED:', 'QUESTION:', 'PROPOSED DECISION:', 'QUESTION FOR SHOWRUNNER:', decision ids like D-001, and file names.
- Keep the names of gods, spirits and mythic figures unchanged (see the 'Never change' line in the glossary).
- Read glossary-tr.md first and follow it exactly:
  * Section 1 (in-world names: places, factions, systems, items): ALWAYS use the Turkish given there,
    with correct Turkish grammar and suffixes (e.g. Drowned Bell'i -> Batık Çan'ı, the keepers' guild -> bekçiler loncası).
  * In-world names NOT in the glossary: translate them into natural Turkish too, and use the same
    Turkish every time in this file.
  * Section 2 (generic game-development terms like core loop, loot, shard, instanced, boss): keep in
    English, with a Turkish suffix after an apostrophe (loot'u, shard'lar).
  * Names listed as 'never change' and anything the glossary keeps in English stay as written."""


def translate_prompt(rel: str, lang: Language, context: tuple[str, str] | None = None) -> str:
    """The prompt for the work file `rel`; `context` = (the session, its translated copy) when
    earlier parts are already translated."""
    if lang.code == "tr":
        return _turkish_prompt(rel, context)
    return f"""Read the file {rel} (in the folder you are running in) and translate ALL of it into natural, fluent {lang.name}.
Rules:
- Output ONLY the translated Markdown — no preface, no notes, no code fences around it.
{PARTS_RULE}{_context_rule(context)}
- Translate everything; do not summarise, shorten or skip anything.
- Keep the Markdown structure (headings, lists, bold) exactly.
- Keep the heading '## Synthesis' exactly as it is, in English. Translate the other headings, including the word 'round' in '### Claude — round 2'.
- Keep these markers in English so the scripts can find them: 'PROPOSED:', 'QUESTION:', 'PROPOSED DECISION:', 'QUESTION FOR SHOWRUNNER:', decision ids like D-001, and file names.
- If glossary-{lang.code}.md exists, read it first and follow it exactly: use the translations it gives,
  and keep in English whatever it says to keep.
- Names the glossary doesn't list: translate them naturally, and use the same translation every time in this file."""


def target_languages(cfg: Config, wanted: str | None = None) -> list[Language]:
    """The languages to translate into: one the project has (`wanted`), else all of them."""
    if not cfg.languages:
        raise ConfigError("This project has no translation languages. Add some to its project.toml, "
                          'e.g. [translation] languages = ["tr"]')
    if wanted is None:
        return cfg.translations
    if wanted not in cfg.languages:
        raise ConfigError(f"This project doesn't translate into {wanted!r} (it has: {', '.join(cfg.languages)}).")
    return [cfg.language(wanted)]


# --- what is translated already -----------------------------------------------------------------

def cache_path(src: Path, code: str) -> Path:
    return src.parent / ".translated" / f"{src.name.removesuffix('.md')}.{code}.json"


def _kinds(parts: list[str]) -> list[str]:
    return [session.part_kind(p) for p in parts]


def _known(src: Path, code: str, english: list[str]) -> dict[str, str]:
    """The translations there are, by the key of their English part."""
    copy, cache = session.translation_path(src, code), cache_path(src, code)
    on_disk = session.split_parts(copy.read_text(encoding="utf-8")) if copy.exists() else []
    if cache.exists():
        try:
            kept = json.loads(cache.read_text(encoding="utf-8"))["parts"]
            keys, texts = [e["key"] for e in kept], [e["text"] for e in kept]
        except (ValueError, KeyError, TypeError):
            keys, texts = [], []
        if keys:
            if _kinds(on_disk) == _kinds(texts):  # the copy still lines up: hand edits in it win
                texts = on_disk
            return {k: tx.strip("\n") for k, tx in zip(keys, texts)}
    # a copy from before parts were kept: it was made from the session as it was then, which only
    # grew since, so its parts are the English ones from the start, as long as they line up
    known = {}
    for en, tx in zip(english, on_disk):
        if session.part_kind(en) != session.part_kind(tx):
            break
        known[session.part_key(en)] = tx.strip("\n")
    return known


def needs_translation(src: Path, lang: str) -> bool:
    """True when the translated copy is missing or some part of the session isn't translated yet."""
    english = session.split_parts(src.read_text(encoding="utf-8"))
    known = _known(src, lang, english)
    return (not session.translation_path(src, lang).exists()
            or any(session.part_key(p) not in known for p in english))


# --- translating -------------------------------------------------------------------------------

_PART_LINE = re.compile(r"^[ \t]*<!--\s*part\s+(\d+)\s*-->[ \t]*$", re.M)


def _split_reply(reply: str, numbers: list[int]) -> dict[int, str] | None:
    """The translated parts by number, or None when the reply lost or mixed up the part lines.
    Anything before the first part line (a preface) is dropped."""
    pieces = _PART_LINE.split(reply)
    found = [int(n) for n in pieces[1::2]]
    if found != numbers:
        if len(numbers) == 1 and not found and reply.strip():
            return {numbers[0]: reply.strip("\n")}  # one part: the reply is its translation
        return None
    texts = [tx.strip("\n") for tx in pieces[2::2]]
    return None if not all(texts) else dict(zip(numbers, texts))


def _ask(cfg: Config, src: Path, lang: Language, todo: dict[int, str],
         context: tuple[str, str] | None) -> dict[int, str] | None:
    work = cache_path(src, lang.code).with_suffix(".todo.md")
    work.parent.mkdir(parents=True, exist_ok=True)
    work.write_text("".join(f"<!-- part {n} -->\n\n{text.strip()}\n\n" for n, text in todo.items()),
                    encoding="utf-8")
    try:
        rel = work.resolve().relative_to(cfg.project_dir.resolve()).as_posix()
        reply = agents.ask(cfg, cfg.translator, translate_prompt(rel, lang, context))
    finally:
        work.unlink(missing_ok=True)
    return _split_reply(reply, list(todo))


def _translate_parts(cfg: Config, src: Path, lang: Language, todo: dict[int, str],
                     context: tuple[str, str] | None) -> dict[int, str]:
    """All of `todo` in one call; if the reply's parts don't line up, one call per part."""
    got = _ask(cfg, src, lang, todo, context)
    if got is not None:
        return got
    if len(todo) == 1:
        raise agents.AgentError(f"{cfg.translator} gave no usable {lang.name} translation")
    info(f"  (the {lang.name} translation lost its part markers; translating part by part)")
    got = {}
    for n, text in todo.items():
        one = _ask(cfg, src, lang, {n: text}, context)
        if one is None:
            raise agents.AgentError(f"{cfg.translator} gave no usable {lang.name} translation")
        got |= one
    return got


def _save(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def translate_session(cfg: Config, src: Path, lang: Language, *, fresh: bool = False) -> Path:
    """Bring <name>.<code>.md up to date with `src`: only the parts not translated yet go to the
    translator. fresh=True translates every part again. Returns the copy's path."""
    if session.translation_lang(src):
        raise ValueError(f"That is already a translated file: {src.name}")
    out = session.translation_path(src, lang.code)
    english = session.split_parts(src.read_text(encoding="utf-8"))
    keys = [session.part_key(p) for p in english]
    known = {} if fresh else _known(src, lang.code, english)
    todo = {n: p for n, (p, k) in enumerate(zip(english, keys), 1) if k not in known}
    if todo:
        rel = src.resolve().relative_to(cfg.project_dir.resolve()).as_posix()
        how = "all of it" if len(todo) == len(english) else f"{len(todo)} new part(s) of {len(english)}"
        info(f"→ Translating {rel} to {lang.name} with {cfg.translator} ({how}) …")
        context = (rel, f"discussion/{out.name}") if known and out.exists() else None
        for n, text in _translate_parts(cfg, src, lang, todo, context).items():
            known[keys[n - 1]] = text
    cache = cache_path(src, lang.code)
    if not todo and out.exists() and cache.exists():
        info(f"  ({out.name} is up to date)")
        return out
    texts = [known[k] for k in keys]
    cache.parent.mkdir(parents=True, exist_ok=True)
    _save(cache, json.dumps({"parts": [{"key": k, "text": tx} for k, tx in zip(keys, texts)]},
                            ensure_ascii=False, indent=1) + "\n")
    _save(out, "\n".join(tx + "\n" for tx in texts))
    return out
