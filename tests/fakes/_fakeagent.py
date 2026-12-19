"""Shared logic for the fake `claude`, `agy` and `codex` executables used in tests.

`codex exec … -- <prompt>` takes the prompt last and also writes the reply to the file given with
--output-last-message (printing progress noise on stdout, as the real one prints more than the reply).

The fakes pick a canned reply from the prompt's wording (discussion turn, synthesis,
translation, bible update, bible review) and run from the agent's working directory,
like the real CLIs. Behaviour knobs (environment variables):

  FAKE_AGENT_LOG    append one JSON line per call: {"bin", "argv", "cwd", "tty"}
  FAKE_AGENT_REPLY  print exactly this instead of a canned reply
  FAKE_AGENT_FAIL   "1", "claude" or "agy" (or "gemini"): exit 1 with a message on stderr
  FAKE_AGENT_FENCE  "1": wrap translations in a ``` code fence (models sometimes do)
  FAKE_AGENT_EMPTY  "1": print nothing
  FAKE_AGY_TTY_BUG  "0" turns off agy's real-world bug: silent when stdout is not a terminal
  FAKE_AGY_PTY_EMPTY "1": agy is silent on a terminal too (to test the fallbacks)
  FAKE_AGENT_SLEEP  seconds to wait before answering (to test timeouts)

`--version` alone prints "<name> 0.0.0 (fake)" (for `wr doctor`).

Keep this file Python-3.9 compatible: it may run under the Mac's system python3.
"""

import json
import os
import re
import sys
import time


def _arg(argv, flag):
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def _round(prompt):
    m = re.search(r"\(round (\d+)\)", prompt) or re.search(r"\bround (\d+)\b", prompt)
    return int(m.group(1)) if m else 1


def _translate(text):
    """A deterministic stand-in for a Turkish translation: change the structural parts only."""
    text = re.sub(r"^# Session: ", "# Oturum: ", text, flags=re.M)
    text = re.sub(r"^(### (?:Claude|Gemini)) — round (\d+)", r"\1 — \2. tur", text, flags=re.M)
    text = re.sub(r"^## Synthesis\s*$", "## Özet", text, flags=re.M)
    text = re.sub(r"^## Continued ", "## Devam ", text, flags=re.M)
    return text


def _turn(name, prompt):
    n = _round(prompt)
    other = "Gemini" if name != "Gemini" else "Claude"
    return (
        f"{name} fake turn for round {n}. Answering {other}'s latest point: the Glow drain is too fast.\n"
        "\n"
        f"- A concrete proposal from {name} in round {n}.\n"
        "\n"
        f"PROPOSED DECISION: {name} round {n} proposal is locked as written.\n"
        f"QUESTION FOR SHOWRUNNER: Does {name}'s round {n} idea fit the brief?\n"
    )


SYNTHESIS = """**Summary:** The fake agents agreed on one thing and argued about another.

**Proposed decisions** (things both sides converged on; one per line, each self-contained and specific):
- PROPOSED: The valley has exactly three states: Slack, Rising and Spring.
- PROPOSED: Lamp nights run about 10 minutes.

**Still disputed** (each with both positions in one line):
- Camera: Claude wants isometric, Gemini wants third-person.

**Questions for the showrunner** (only things a human must decide):
- QUESTION: Is the tone a quiet melancholy or a bright epic?
- QUESTION: What is the monthly hosting budget?

**Suggested next topic:** Factions and the clan system.
"""

REVIEW = """1. Contradictions — none found in this fake review.
2. Draft content — bible/01-world.md is thin.
3. Gaps — the lamp loop has no story reason.
4. PROPOSED DECISION: Add a world map to bible/01-world.md.
5. QUESTION FOR SHOWRUNNER: Should the bible cover the Underworld yet?
"""


def _reply(name, argv, prompt):
    if "note-taker" in prompt:
        return SYNTHESIS
    into = re.search(r"translate ALL of it into natural, fluent (\w+)\.", prompt)
    if into:
        m = re.search(r"Read the file (\S+)", prompt)
        if not m or not os.path.isfile(m.group(1)):
            return "I could not find the file to translate.\n"
        with open(m.group(1), encoding="utf-8") as f:
            text = f.read()
        # Turkish: the structural parts change, as the Turkish rules ask; other languages keep
        # '## Synthesis' (their rules say so) and get the language in the session's title.
        # The '<!-- part N -->' lines stay, as the prompt asks.
        if into.group(1) == "Turkish":
            out = _translate(text)
        else:
            out = re.sub(r"^# Session: ", "# Session (%s): " % into.group(1), text, flags=re.M)
        if os.environ.get("FAKE_AGENT_FENCE") == "1":
            out = "```markdown\n" + out.rstrip("\n") + "\n```\n"
        return out
    if "update the files in bible/" in prompt:
        if name == "Codex":
            allowed = _arg(argv, "--sandbox") == "workspace-write"
        else:
            allowed = _arg(argv, "--permission-mode") == "acceptEdits" and "Write" in (_arg(argv, "--allowedTools") or "")
        if not allowed:
            return "I was not allowed to edit files, so the bible is unchanged.\n"
        os.makedirs("bible", exist_ok=True)
        with open(os.path.join("bible", "CHANGELOG.md"), "a", encoding="utf-8") as f:
            f.write("\n## Fake update\n- Reflected every locked decision.\n")
        return "Changed: bible/CHANGELOG.md\n"
    if "Review the bible" in prompt:
        return REVIEW
    return _turn(name, prompt)


def run(name):
    argv = sys.argv[1:]
    tty = sys.stdout.isatty()

    log = os.environ.get("FAKE_AGENT_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"bin": name.lower(), "argv": argv, "cwd": os.getcwd(), "tty": tty}) + "\n")

    fail = os.environ.get("FAKE_AGENT_FAIL", "")
    if fail in ("1", name.lower(), os.path.basename(sys.argv[0])):
        sys.stderr.write(f"fake {name.lower()}: simulated failure\n")
        return 1

    if argv == ["--version"]:
        sys.stdout.write(f"{name.lower()} 0.0.0 (fake)\n")
        return 0

    prompt = argv[-1] if name == "Codex" and "--" in argv else _arg(argv, "-p")
    if prompt is None:
        sys.stderr.write(f"fake {name.lower()}: missing -p <prompt>\n")
        return 2

    if os.environ.get("FAKE_AGENT_SLEEP"):
        time.sleep(float(os.environ["FAKE_AGENT_SLEEP"]))
    if os.environ.get("FAKE_AGENT_EMPTY") == "1":
        return 0
    if name == "Gemini" and tty and os.environ.get("FAKE_AGY_PTY_EMPTY") == "1":
        return 0
    if name == "Gemini" and not tty and os.environ.get("FAKE_AGY_TTY_BUG", "1") != "0":
        return 0  # the real agy bug: nothing at all on a pipe

    text = os.environ.get("FAKE_AGENT_REPLY") or _reply(name, argv, prompt)

    if name == "Gemini" and tty:
        # What agy really writes into a pseudo-terminal: a title (OSC), colours (CSI),
        # CRLF line ends and a literal ^D echoed at the start of the last line.
        body = text.replace("\n", "\r\n")
        text = "\x1b]0;agy\x07\x1b[?25l\x1b[32m" + body + "\x1b[0m^D\x04\x1b[?25h"
    if name == "Codex" and _arg(argv, "--output-last-message"):
        with open(_arg(argv, "--output-last-message"), "w", encoding="utf-8") as f:
            f.write(text)
        text = "[codex] thinking…\n" + text  # the progress noise the reply file leaves out
    sys.stdout.write(text)
    sys.stdout.flush()
    return 0
