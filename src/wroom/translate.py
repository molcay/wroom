"""Translating a session into the project's languages, glossary-driven.

The result is `<name>.<code>.md` next to the English file. The English markers the tools parse
(PROPOSED:, QUESTION:, …) stay untranslated. Turkish keeps the rules of the first version
('## Synthesis' becomes '## Özet'); in every other language '## Synthesis' stays as it is.
"""

from __future__ import annotations

from pathlib import Path

from wroom import agents, session
from wroom.config import Config, ConfigError
from wroom.languages import Language
from wroom.ui import info

english_source = session.english_source  # kept here too: the CLI and speech import it from here


def _turkish_prompt(rel: str) -> str:
    return f"""Read the file {rel} (in the folder you are running in) and translate ALL of it into natural, fluent Turkish.
Rules:
- Output ONLY the translated Markdown — no preface, no notes, no code fences around it.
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


def translate_prompt(rel: str, lang: Language) -> str:
    if lang.code == "tr":
        return _turkish_prompt(rel)
    return f"""Read the file {rel} (in the folder you are running in) and translate ALL of it into natural, fluent {lang.name}.
Rules:
- Output ONLY the translated Markdown — no preface, no notes, no code fences around it.
- Translate everything; do not summarise, shorten or skip anything.
- Keep the Markdown structure (headings, lists, bold) exactly.
- Keep the heading '## Synthesis' exactly as it is, in English. Translate the other headings, including the word 'round' in '### Claude — round 2'.
- Keep these markers in English so the scripts can find them: 'PROPOSED:', 'QUESTION:', 'PROPOSED DECISION:', 'QUESTION FOR SHOWRUNNER:', decision ids like D-001, and file names.
- If glossary-{lang.code}.md exists, read it first and follow it exactly: use the translations it gives,
  and keep in English whatever it says to keep.
- Names the glossary doesn't list: translate them naturally, and use the same translation every time in this file."""


def needs_translation(src: Path, lang: str) -> bool:
    """True when the translated copy is missing or older than the English file."""
    out = session.translation_path(src, lang)
    return not out.exists() or out.stat().st_mtime < src.stat().st_mtime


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


def translate_session(cfg: Config, src: Path, lang: Language, *, force: bool = True) -> Path:
    """Translate `src` into `lang` and save it as <name>.<code>.md; returns that path.
    With force=False an up-to-date translation is kept as it is."""
    if session.translation_lang(src):
        raise ValueError(f"That is already a translated file: {src.name}")
    out = session.translation_path(src, lang.code)
    if not force and not needs_translation(src, lang.code):
        return out
    rel = src.resolve().relative_to(cfg.project_dir.resolve()).as_posix()
    info(f"→ Translating {rel} to {lang.name} with {cfg.translator} …")
    prompt = translate_prompt(rel, lang)
    text = agents.ask(cfg, cfg.translator, prompt)
    tmp = out.with_name(out.name + ".part")
    tmp.write_text(text + "\n", encoding="utf-8")  # agents.clean_output already dropped a wrapping fence
    tmp.replace(out)
    return out
