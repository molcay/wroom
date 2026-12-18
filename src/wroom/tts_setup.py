"""`wr setup-tts`: download the Piper voices into .tts/piper-voices/ and check both engines.

Piper's own downloader hangs forever on a stalled connection, so this one has a stall timeout and
resumes partial downloads with HTTP Range requests (up to 5 times), via a `.part` file.
"""

from __future__ import annotations

import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from wroom.config import Config, ConfigError
from wroom.languages import SOURCE
from wroom.ui import info

BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
STALL_TIMEOUT = 30.0
MAX_RESUMES = 5
CHUNK = 64 * 1024


class DownloadError(Exception):
    pass


def voice_url(name: str, base_url: str = BASE_URL) -> str:
    """en_US-lessac-medium → <base>/en/en_US/lessac/medium/en_US-lessac-medium"""
    try:
        lang_region, rest = name.split("-", 1)
        speaker, quality = rest.rsplit("-", 1)
    except ValueError:
        raise DownloadError(f"not a Piper voice name: {name} (expected e.g. en_US-lessac-medium)") from None
    lang = lang_region.split("_", 1)[0]
    return f"{base_url}/{lang}/{lang_region}/{speaker}/{quality}/{name}"


def _progress(done: int, total: int | None, started: float) -> None:
    if not sys.stderr.isatty():
        return
    rate = done / max(time.monotonic() - started, 1e-6) / 1e6
    if total:
        bar = "#" * int(30 * done / total)
        sys.stderr.write(f"\r  [{bar:<30}] {done / total:6.1%}  {done / 1e6:6.1f} MB  {rate:5.1f} MB/s")
    else:
        sys.stderr.write(f"\r  {done / 1e6:6.1f} MB  {rate:5.1f} MB/s")
    sys.stderr.flush()


def download(url: str, dest: Path, *, stall_timeout: float = STALL_TIMEOUT, max_resumes: int = MAX_RESUMES) -> None:
    """Download url to dest through dest.part, resuming after a stall or a dropped connection."""
    part = dest.with_name(dest.name + ".part")
    attempts = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "wroom-setup-tts"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=stall_timeout) as resp:
                if have and resp.status != 206:  # the server ignored Range: start over
                    have = 0
                length = resp.headers.get("Content-Length")
                total = have + int(length) if length else None
                started, done = time.monotonic(), have
                with part.open("ab" if have else "wb") as f:
                    while True:
                        chunk = resp.read(CHUNK)  # raises a timeout when nothing arrives for stall_timeout
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        _progress(done, total, started)
                if sys.stderr.isatty():
                    sys.stderr.write("\n")
                if total is not None and done < total:
                    raise ConnectionError(f"connection closed at {done} of {total} bytes")
            part.replace(dest)
            return
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:  # range not satisfiable: the .part is already complete
                part.replace(dest)
                return
            raise DownloadError(f"{url}: HTTP {e.code}") from e
        except (TimeoutError, ConnectionError, urllib.error.URLError, OSError) as e:
            attempts += 1
            if attempts > max_resumes:
                raise DownloadError(f"{url}: gave up after {max_resumes} resumes ({e})") from e
            info(f"\n  (connection stalled or dropped — resuming, attempt {attempts + 1} of {max_resumes + 1})")
            time.sleep(min(2.0, stall_timeout))


def download_voice(cfg: Config, name: str, base_url: str = BASE_URL) -> bool:
    """Fetch <name>.onnx.json and <name>.onnx unless both are there. True if the voice is ready."""
    folder = cfg.piper_voices
    folder.mkdir(parents=True, exist_ok=True)
    onnx, conf = folder / f"{name}.onnx", folder / f"{name}.onnx.json"
    if onnx.exists() and conf.exists():
        print(f"✓ Piper voice {name} already downloaded")
        return True
    url = voice_url(name, base_url)
    print(f"• Downloading Piper voice {name} …", flush=True)
    try:
        download(url + ".onnx.json", conf)
        download(url + ".onnx", onnx)
    except DownloadError as e:
        print(f"✗ Could not download {name}: {e}\n  Check your internet and run `wr setup-tts` again (it resumes).")
        return False
    print(f"✓ {name}")
    return True


TEST_SENTENCES = {"en": "Hello, this is a test.", "tr": "Merhaba, bu bir deneme.",
                  "de": "Hallo, das ist ein Test.", "fr": "Bonjour, ceci est un essai.",
                  "es": "Hola, esto es una prueba."}


def piper_voices(cfg: Config) -> list[str]:
    """The Piper voices the project needs: English and each translation language that has one."""
    voices = []
    for code in (SOURCE, *cfg.languages):
        try:
            voices.append(cfg.voice("piper", code))
        except ConfigError:
            info(f"  (no Piper voice for {cfg.language(code).name}; set [audio.voices.{code}] piper in project.toml)")
    return list(dict.fromkeys(voices))


def check_engines(cfg: Config) -> None:
    """Say a short sentence with each engine, in the project's first translation language
    (English if it has none), to show they work."""
    from wroom import speech

    code = cfg.languages[0] if cfg.languages else SOURCE
    name = cfg.language(code).name
    text = TEST_SENTENCES.get(code, TEST_SENTENCES[SOURCE])
    with tempfile.TemporaryDirectory() as tmp:
        for engine in speech.ENGINES:
            why, voice = "the audio file is empty", "?"
            try:
                voice = speech.voice_for(cfg, engine, code)
                out = speech.SYNTH[engine](cfg, text, code, Path(tmp) / f"check.{engine}")
                ok = out.stat().st_size > 0
            except Exception as e:  # noqa: BLE001 — report and carry on
                ok, why = False, str(e)
            if ok:
                print(f"✓ {engine} works ({name} voice {voice})")
            else:
                print(f"✗ {engine} test failed: {why}" + (" (no internet?)" if engine == "edge" else ""))


def setup_tts(cfg: Config, voices: list[str] | None = None, check: bool = True) -> bool:
    voices = voices or piper_voices(cfg)
    ok = all([download_voice(cfg, v) for v in voices])
    if check:
        check_engines(cfg)
    size = sum(p.stat().st_size for p in cfg.piper_voices.glob("*") if p.is_file()) / 1e6
    print(f"• Piper voices use {size:.0f} MB in {cfg.piper_voices}")
    print("\nCompare the engines:  wr compare-voices")
    return ok
