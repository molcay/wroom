"""The languages a session can be translated into and read aloud in.

Sessions are written in English. A project lists its translation languages in project.toml
(`[translation] languages = ["tr"]`); each gets a copy `<session>.<code>.md`. Turkish has its own
rules (kept from the first version); any other language gets generic ones. A language this table
doesn't know needs a name in `[translation.names]`, and voices in `[audio.voices.<code>]` for audio.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

CODE_OK = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")

# How the markers the tools parse are read aloud. Languages without their own use English.
_MARKERS_EN = (("PROPOSED DECISION:", "Proposed decision:"), ("QUESTION FOR SHOWRUNNER:", "Question for you:"),
               ("PROPOSED:", "Proposal:"), ("QUESTION:", "Question:"))
_MARKERS_TR = (("PROPOSED DECISION:", "Karar önerisi:"), ("QUESTION FOR SHOWRUNNER:", "Sana bir soru:"),
               ("PROPOSED:", "Öneri:"), ("QUESTION:", "Soru:"))


@dataclass(frozen=True)
class Language:
    code: str
    name: str                                  # in English, as the prompts name it
    edge: str = ""                             # default edge-tts voice
    piper: str = ""                            # default Piper voice
    markers: tuple[tuple[str, str], ...] = field(default=_MARKERS_EN)
    range_word: str = "to"                     # "0–100" → "0 to 100"


KNOWN: dict[str, Language] = {lang.code: lang for lang in (
    Language("en", "English", "en-US-AvaNeural", "en_US-lessac-medium"),
    Language("tr", "Turkish", "tr-TR-EmelNeural", "tr_TR-dfki-medium", _MARKERS_TR, "ile"),
    Language("de", "German", "de-DE-KatjaNeural", "de_DE-thorsten-medium"),
    Language("fr", "French", "fr-FR-DeniseNeural", "fr_FR-siwis-medium"),
    Language("es", "Spanish", "es-ES-ElviraNeural", "es_ES-davefx-medium"),
    Language("it", "Italian", "it-IT-ElsaNeural"),
    Language("pt", "Portuguese", "pt-BR-FranciscaNeural"),
    Language("nl", "Dutch", "nl-NL-ColetteNeural"),
    Language("pl", "Polish", "pl-PL-ZofiaNeural"),
    Language("ru", "Russian", "ru-RU-SvetlanaNeural"),
    Language("uk", "Ukrainian", "uk-UA-PolinaNeural"),
    Language("az", "Azerbaijani", "az-AZ-BanuNeural"),
    Language("kk", "Kazakh", "kk-KZ-AigulNeural"),
    Language("uz", "Uzbek", "uz-UZ-MadinaNeural"),
    Language("ar", "Arabic", "ar-SA-ZariyahNeural"),
    Language("ja", "Japanese", "ja-JP-NanamiNeural"),
    Language("ko", "Korean", "ko-KR-SunHiNeural"),
    Language("zh", "Chinese", "zh-CN-XiaoxiaoNeural"),
)}

SOURCE = "en"  # the language sessions are written in


class LanguageError(ValueError):
    pass


def language(code: str, names: dict[str, str] | None = None) -> Language:
    """The Language for a code; `names` (from [translation.names]) names the ones not in KNOWN."""
    names = names or {}
    if code in KNOWN:
        lang = KNOWN[code]
        return Language(code, names[code], lang.edge, lang.piper, lang.markers, lang.range_word) \
            if code in names else lang
    if not CODE_OK.match(code):
        raise LanguageError(f"not a language code: {code!r} (use e.g. tr, de, pt-BR)")
    if code not in names:
        raise LanguageError(f"wroom doesn't know the language {code!r}: give it a name in "
                            f'project.toml, e.g. [translation.names] {code} = "Klingon"')
    return Language(code, names[code])
