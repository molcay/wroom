"""Sessions as audio, in English and the project's translation languages.

Two engines, both as libraries: **edge** (Microsoft neural voices through `edge-tts`, online) and
**piper** (offline, `piper-tts` with voices in .tts/piper-voices/). Files are saved as
`<project>/discussion/audio/<stem>.<lang>[.summary][.sample].<engine>.(mp3|m4a)`.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

from wroom import session
from wroom.config import Config, ConfigError
from wroom.languages import KNOWN, SOURCE
from wroom.ui import info

ENGINES = ("edge", "piper")
SAMPLE_WORDS = 150
EDGE_TIMEOUT = 600.0


class SpeechError(Exception):
    pass


# --- Markdown → text for reading aloud ---------------------------------------------------------

M, S = re.M, re.S


def to_speech(md: str, lang: str) -> str:
    spoken = KNOWN.get(lang, KNOWN[SOURCE])  # markers and ranges are read in English where we have no words
    t = md
    t = re.sub(r"^```.*?^```[ \t]*$", "", t, flags=M | S)                      # code blocks
    t = re.sub(r"<!--.*?-->", "", t, flags=S)                                  # comments
    t = re.sub(r"^\^D", "", t, flags=M)                                        # stray ^D
    t = re.sub(r"^_[^\n]*_[ \t]*$", "", t, flags=M)                            # _Started …_ lines
    t = re.sub(r"^#{1,6}\s*(%s)\s+(?:—|–|-)\s+(.*?)\s*$" % "|".join(session.SPEAKERS), r"\n\1, \2.\n", t, flags=M)
    t = re.sub(r"^#{1,6}\s*(.+?)\s*$", r"\n\1.\n", t, flags=M)                 # headings → sentences
    t = re.sub(r"^\s*---+\s*$", "", t, flags=M)                                # rules
    t = re.sub(r"^\s*[-*]\s+\[[ xX]\]\s+", "", t, flags=M)                     # checkboxes
    t = re.sub(r"^\s*[-*]\s+", "", t, flags=M)                                 # bullets
    t = re.sub(r"^\s*(\d+)\.\s+", r"\1. ", t, flags=M)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)                             # links → their text
    t = re.sub(r"`([^`]*)`", r"\1", t)                                         # inline code
    t = re.sub(r"(\*\*|__|\*)(\S.*?\S|\S)\1", r"\2", t)                        # bold / italic
    t = re.sub(r"^[ \t]*\|?[ \t]*:?-{2,}.*$", "", t, flags=M)                  # table separator rows
    t = re.sub(r"^[ \t]*\|[ \t]*", "", t, flags=M)                             # table row edges
    t = re.sub(r"[ \t]*\|[ \t]*$", ".", t, flags=M)
    t = re.sub(r"[ \t]*\|[ \t]*", ", ", t)                                     # table cells
    t = re.sub(r"(\d)\s*(?:–|—)\s*(\d)", rf"\1 {spoken.range_word} \2", t)  # ranges
    t = re.sub(r"\s*(?:—|–)\s*", ", ", t)                                      # other long dashes
    for marker, words in spoken.markers:
        t = t.replace(marker, words)
    t = re.sub(r"\.\.+\n", ".\n", t)
    return re.sub(r"\n{3,}", "\n\n", t)


_SUMMARY_HEADING = re.compile(r"^## (Synthesis|Özet|Sentez)\b.*$", re.M)


def summary_only(md: str) -> str:
    """The last summary section (English or Turkish heading), heading included."""
    headings = list(_SUMMARY_HEADING.finditer(md))
    if not headings:
        return ""
    return headings[-1].group(0) + "\n" + session.last_synthesis(md) + "\n"


def first_words(text: str, n: int = SAMPLE_WORDS) -> str:
    """About the first n words, ending at the end of a sentence."""
    out, count = [], 0
    for sentence in re.split(r"(?<=[.!?:])\s+", text):
        out.append(sentence + "\n")
        count += len(sentence.split())
        if count >= n:
            break
    return "".join(out)


# --- speed and voices --------------------------------------------------------------------------

def edge_rate(speed: float) -> str:
    """SPEED 1.15 → '+15%' (rounded half away from zero, like the shell's awk)."""
    v = (speed - 1) * 100
    return "%+d%%" % (int(v - 0.5) if v < 0 else int(v + 0.5))


def piper_length_scale(speed: float) -> float:
    return 1 / speed


def voice_for(cfg: Config, engine: str, lang: str) -> str:
    try:
        return cfg.voice(engine, lang)
    except ConfigError as e:
        raise SpeechError(str(e)) from None


def piper_model(cfg: Config, voice: str) -> Path:
    return cfg.piper_voices / f"{voice}.onnx"


# --- engines -----------------------------------------------------------------------------------

def synth_edge(cfg: Config, text: str, lang: str, base: Path) -> Path:
    import edge_tts

    voice, rate = voice_for(cfg, "edge", lang), edge_rate(cfg.speed)
    info(f"→ edge · {lang} · voice '{voice}' · rate {rate} (needs internet)")
    out = base.with_name(base.name + ".mp3")
    tmp = out.with_name(f".{out.name}.part")

    async def run() -> None:
        await asyncio.wait_for(edge_tts.Communicate(text, voice, rate=rate).save(str(tmp)), EDGE_TIMEOUT)

    try:
        asyncio.run(run())
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise SpeechError("no audio came back")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise SpeechError(f"edge-tts failed ({e or type(e).__name__}) — offline, or a wrong voice name? "
                          "List voices with: uvx edge-tts --list-voices") from e
    tmp.replace(out)
    return out


def to_m4a(wav: Path) -> Path:
    """WAV → AAC .m4a with macOS's afconvert when it is there; otherwise keep the WAV."""
    afconvert = shutil.which("afconvert")
    if not afconvert:
        return wav
    m4a = wav.with_suffix(".m4a")
    tmp = m4a.with_name(f".{m4a.name}.part")
    r = subprocess.run([afconvert, "-f", "m4af", "-d", "aac", str(wav), str(tmp)], capture_output=True)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        return wav
    tmp.replace(m4a)
    wav.unlink()
    return m4a


def synth_piper(cfg: Config, text: str, lang: str, base: Path) -> Path:
    from piper_tts import PiperVoice, SynthesisConfig

    voice = voice_for(cfg, "piper", lang)
    model = piper_model(cfg, voice)
    if not model.exists():
        raise SpeechError(f"piper voice {voice} is not downloaded — run: wr setup-tts")
    scale = piper_length_scale(cfg.speed)
    info(f"→ piper · {lang} · voice '{voice}' · length-scale {scale:.2f}")
    wav = base.with_name(base.name + ".wav")
    tmp = wav.with_name(f".{wav.name}.part")
    try:
        pv = PiperVoice.load(model)
        with wave.open(str(tmp), "wb") as w:
            pv.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=scale, sentence_silence=0.3))
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise SpeechError(f"piper failed: {e}") from e
    tmp.replace(wav)
    return to_m4a(wav)


SYNTH: dict[str, Callable[[Config, str, str, Path], Path]] = {"edge": synth_edge, "piper": synth_piper}


def available(cfg: Config, engine: str) -> bool:
    if engine == "edge":
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False
        return True
    if engine == "piper":
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            return False
        return any(cfg.piper_voices.glob("*.onnx"))
    return False


def choose_engines(cfg: Config, engine: str) -> list[str]:
    """auto → edge, falling back to piper if edge fails; all → every installed engine."""
    if engine == "auto":
        engines = [e for e in ENGINES if available(cfg, e)]
    elif engine == "all":
        engines = [e for e in ENGINES if available(cfg, e)]
        for e in ENGINES:
            if e not in engines:
                info(f"  (skipping {e}: not installed — run: wr setup-tts)")
    elif engine in ENGINES:
        if not available(cfg, engine):
            raise SpeechError(f"{engine} is not installed. Run: wr setup-tts")
        engines = [engine]
    else:
        raise SpeechError("--engine must be auto, edge, piper or all")
    if not engines:
        raise SpeechError("No speech engine installed. Run: wr setup-tts")
    return engines


# --- the command -------------------------------------------------------------------------------

def audio_base(cfg: Config, src: Path, lang: str, engine: str, summary: bool, sample: bool) -> Path:
    """discussion/audio/<stem>.<lang>[.summary][.sample].<engine> — the extension comes later."""
    name = f"{src.name.removesuffix('.md')}.{lang}"
    if summary:
        name += ".summary"
    if sample:
        name += ".sample"
    return cfg.audio / f"{name}.{engine}"


def speech_text(md: str, lang: str, summary: bool, sample: bool) -> str:
    text = to_speech(summary_only(md) if summary else md, lang)
    return first_words(text) if sample else text


def audio_languages(cfg: Config, wanted: str = "all") -> tuple[str, ...]:
    """'all' → English and every translation language; else one of those."""
    every = (SOURCE, *cfg.languages)
    if wanted == "all":
        return every
    if wanted not in every:
        raise SpeechError(f"--lang must be all or one of: {', '.join(every)} (got {wanted!r})")
    return (wanted,)


def listen(cfg: Config, src: Path, langs: tuple[str, ...], engine: str = "auto",
           summary: bool = False, sample: bool = False) -> list[Path]:
    """Make audio for an English session and/or its translated copies. Returns the files made.
    A copy is (re)translated first when it is missing or older than the English file."""
    from wroom import translate

    src = session.english_source(src)
    engines = choose_engines(cfg, engine)
    cfg.audio.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for lang in langs:
        if lang != SOURCE:
            if translate.needs_translation(src, lang):
                translate.translate_session(cfg, src, cfg.language(lang))
            md_path = session.translation_path(src, lang)
        else:
            md_path = src
        text = speech_text(md_path.read_text(encoding="utf-8"), lang, summary, sample)
        if not text.strip():
            raise SpeechError(f"Nothing to read in {md_path.name}"
                              + (" (is there a summary section?)" if summary else ""))
        made += _synthesize(cfg, text, lang, src, engines, summary, sample, fallback=engine == "auto")
    if not made:
        raise SpeechError("no audio was made (see the messages above)")
    return made


def _synthesize(cfg, text, lang, src, engines, summary, sample, fallback) -> list[Path]:
    made = []
    for eng in engines:
        try:
            out = SYNTH[eng](cfg, text, lang, audio_base(cfg, src, lang, eng, summary, sample))
        except SpeechError as e:
            info(f"  ({e})")
            continue
        print(f"Saved: discussion/audio/{out.name}", flush=True)
        made.append(out)
        if fallback:  # auto: one engine is enough; the next one is only a fallback
            break
    return made


def play(files: list[Path]) -> None:
    """Play one after another with afplay; Ctrl+C skips to the next file."""
    afplay = shutil.which("afplay")
    if not afplay:
        info("  (no afplay here: open the files yourself)")
        return
    for f in files:
        print(f"\n\033[1m▶ {f.name}\033[0m  (Ctrl+C skips to the next)", flush=True)
        proc = subprocess.Popen([afplay, str(f)])
        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            proc.wait()
