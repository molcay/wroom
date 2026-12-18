"""Calling the agents through their CLIs: `claude -p`, Gemini through `agy -p`, and `codex exec`.

`ask(cfg, agent, prompt, edit=)` is the one way in; the room decides which agent fills which seat.

Contract:
- Every agent is read-only except for the bible update (edit=True). Claude: Read, Glob, Grep, plus
  Edit, Write and acceptEdits to edit. Codex: the read-only sandbox, or workspace-write to edit.
  Gemini (agy) never edits: asking it to is an error.
- Every call runs in the project's folder and excludes every CLAUDE.md above it (the home's, the
  developer's, any parent folder's).
- agy prints nothing when stdout is not a terminal, so it runs under a pseudo-terminal, with
  fallbacks to plain `agy -p` and to `agy-bridge` (GEMINI_MODE=auto|pty|plain|bridge).
- All output is cleaned of terminal noise and of one wrapping code fence. Empty output is an error.
- Every call has a timeout (AGENT_TIMEOUT, default 10 minutes).
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import time

from wroom.config import Config

READ_ONLY_TOOLS = "Read,Glob,Grep"
EDIT_TOOLS = "Read,Glob,Grep,Edit,Write"


class AgentError(Exception):
    """An agent could not be called, failed, timed out or said nothing."""


class AgentTimeout(AgentError):
    """An agent did not finish within AGENT_TIMEOUT."""


# --- output cleanup ----------------------------------------------------------------------------

_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")       # e.g. window titles
_CSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")               # colours, cursor moves
_ESC = re.compile(r"\x1b[()][0-9A-Za-z]|\x1b[=>]")             # charset / keypad switches
_CARET_D_ECHO = re.compile(r"\^D\x08+")                        # the pty echoes our EOF as "^D\b\b"
_CARET_D = re.compile(r"^\^D", re.M)                          # a literal ^D at the start of a line
_FENCE_OPEN = re.compile(r"^```[\w-]*[ \t]*$")


def strip_terminal_noise(text: str) -> str:
    text = _OSC.sub("", text)
    text = _CSI.sub("", text)
    text = _ESC.sub("", text)
    text = _CARET_D_ECHO.sub("", text)
    text = text.replace("\r", "").replace("\x04", "").replace("\x08", "")
    return _CARET_D.sub("", text)


def strip_code_fence(text: str) -> str:
    """Remove one ``` fence wrapped around the whole reply (models sometimes add one)."""
    lines = text.strip("\n").split("\n")
    if len(lines) >= 2 and _FENCE_OPEN.match(lines[0].strip()) and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1])
    return text


def clean_output(text: str) -> str:
    """Terminal noise out, one wrapping code fence out, surrounding blank lines out."""
    return strip_code_fence(strip_terminal_noise(text)).strip("\n")


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


# --- command lines -----------------------------------------------------------------------------

def _resolve(binary: str, what: str, hint: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise AgentError(f"'{binary}' not found. {hint}")
    return path


def claude_args(cfg: Config, prompt: str, *, edit: bool = False) -> list[str]:
    exclude = {"claudeMdExcludes": [str(p) for p in cfg.outside_claude_md]}
    args = [cfg.claude_bin, "-p", prompt]
    if cfg.claude_model:
        args += ["--model", cfg.claude_model]
    args += ["--settings", json.dumps(exclude)]
    if edit:
        args += ["--allowedTools", EDIT_TOOLS, "--permission-mode", "acceptEdits"]
    else:
        args += ["--allowedTools", READ_ONLY_TOOLS]
    return args


def codex_args(cfg: Config, prompt: str, out_file: str, *, edit: bool = False) -> list[str]:
    """`codex exec`, non-interactive. The final message also goes to `out_file`, so progress
    output on stdout never mixes into the reply. The project needn't be a git repository."""
    args = [cfg.codex_bin, "exec", "--sandbox", "workspace-write" if edit else "read-only",
            "--skip-git-repo-check", "--color", "never", "--output-last-message", out_file]
    if cfg.codex_model:
        args += ["--model", cfg.codex_model]
    return args + ["--", prompt]


def agy_args(cfg: Config, prompt: str) -> list[str]:
    args = [cfg.agy_bin, "-p", prompt]
    if cfg.gemini_model:
        args += ["--model", cfg.gemini_model]
    return args


# --- running -----------------------------------------------------------------------------------

def _run_piped(cfg: Config, args: list[str], name: str) -> str:
    """Run with stdout on a pipe, in our process group (so the web UI's Stop reaches it)."""
    try:
        proc = subprocess.Popen(args, cwd=cfg.project_dir,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    except OSError as e:
        raise AgentError(f"could not start {name}: {e}") from e
    try:
        out, _ = proc.communicate(timeout=cfg.agent_timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AgentTimeout(f"{name} did not answer within {cfg.agent_timeout:.0f} s (AGENT_TIMEOUT)") from None
    finally:
        if proc.poll() is None:  # Ctrl+C or another exception while waiting
            proc.kill()
            proc.wait()
    if proc.returncode != 0:
        raise AgentError(f"{name} failed (exit code {proc.returncode})")
    return _decode(out)


def _child_takes_terminal() -> None:
    """In the child: new session with the pty as controlling terminal, like `script` does."""
    os.setsid()
    fcntl.ioctl(1, termios.TIOCSCTTY, 0)


def run_in_pty(cfg: Config, args: list[str], name: str) -> str:
    """Run with stdin/stdout/stderr on a pseudo-terminal and return everything it printed.

    Replaces `script -q /dev/null cmd < /dev/null`: the child gets its own session with the pty as
    its controlling terminal, and an EOF (^D) is typed into the terminal, as `script` did when its
    stdin was /dev/null. If we die, closing the pty sends the child SIGHUP.
    """
    master, slave = os.openpty()
    try:
        proc = subprocess.Popen(args, cwd=cfg.project_dir,
                                stdin=slave, stdout=slave, stderr=slave,
                                preexec_fn=_child_takes_terminal)
    except OSError as e:
        os.close(master)
        os.close(slave)
        raise AgentError(f"could not start {name}: {e}") from e
    os.close(slave)
    chunks: list[bytes] = []
    deadline = time.monotonic() + cfg.agent_timeout
    try:
        try:
            os.write(master, b"\x04")
        except OSError:
            pass
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AgentTimeout(f"{name} did not answer within {cfg.agent_timeout:.0f} s (AGENT_TIMEOUT)")
            ready, _, _ = select.select([master], [], [], min(left, 1.0))
            if not ready:
                continue
            try:
                data = os.read(master, 65536)
            except OSError as e:  # Linux: EIO once the child has closed the terminal
                if e.errno != errno.EIO:
                    raise
                break
            if not data:  # macOS: EOF
                break
            chunks.append(data)
        proc.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise AgentTimeout(f"{name} did not exit within {cfg.agent_timeout:.0f} s (AGENT_TIMEOUT)") from None
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        os.close(master)
    if proc.returncode != 0:
        raise AgentError(f"{name} failed (exit code {proc.returncode})")
    return _decode(b"".join(chunks))


def _require_text(name: str, text: str, hint: str = "") -> str:
    if not text.strip():
        raise AgentError(f"{name} returned nothing." + (f" {hint}" if hint else ""))
    return text


# --- the two agents ----------------------------------------------------------------------------

def ask_claude(cfg: Config, prompt: str, *, edit: bool = False) -> str:
    """Ask Claude. Read-only unless edit=True (only the bible update may edit files)."""
    args = claude_args(cfg, prompt, edit=edit)
    args[0] = _resolve(cfg.claude_bin, "claude", "Install Claude Code or set CLAUDE_BIN.")
    return _require_text("Claude", clean_output(_run_piped(cfg, args, "claude")))


GEMINI_HINT = ("Check that 'agy' works interactively (and is signed in), or try:\n"
               "  pipx install agy-headless-bridge && GEMINI_MODE=bridge wr …")


def _log(msg: str) -> None:
    print(f"\033[2m{msg}\033[0m", file=sys.stderr)


def ask_gemini(cfg: Config, prompt: str) -> str:
    """Ask Gemini through agy. Gemini never edits files; its answer is what it prints."""
    mode = cfg.gemini_mode
    if mode == "bridge":
        bridge = _resolve(cfg.agy_bridge_bin, "agy-bridge", "Run: pipx install agy-headless-bridge")
        return _require_text("Gemini", clean_output(_run_piped(cfg, [bridge, prompt], "agy-bridge")), GEMINI_HINT)

    args = agy_args(cfg, prompt)
    args[0] = _resolve(cfg.agy_bin, "agy", "Install the Antigravity CLI or set AGY_BIN.")
    if mode == "plain":
        return _require_text("Gemini", clean_output(_run_piped(cfg, args, "agy")), GEMINI_HINT)
    if mode == "pty":
        return _require_text("Gemini", clean_output(run_in_pty(cfg, args, "agy")), GEMINI_HINT)

    # auto: pseudo-terminal, then plain, then the bridge if it is installed
    try:
        out = clean_output(run_in_pty(cfg, args, "agy"))
        reason = "no output through the pseudo-terminal"
    except AgentTimeout:
        raise  # another try would just wait again
    except AgentError as e:
        out, reason = "", str(e)
    if out.strip():
        return out
    _log(f"  ({reason}; retrying with plain agy -p)")
    out = clean_output(_run_piped(cfg, args, "agy"))
    if out.strip():
        return out
    if shutil.which(cfg.agy_bridge_bin):
        _log("  (still nothing; retrying with agy-bridge)")
        out = clean_output(_run_piped(cfg, [shutil.which(cfg.agy_bridge_bin), prompt], "agy-bridge"))
    return _require_text("Gemini", out, GEMINI_HINT)


# --- Codex, and the one way in -----------------------------------------------------------------

def ask_codex(cfg: Config, prompt: str, *, edit: bool = False) -> str:
    """Ask Codex. Read-only sandbox unless edit=True (only the bible update may edit files)."""
    import tempfile

    binary = _resolve(cfg.codex_bin, "codex", "Install the Codex CLI or set CODEX_BIN.")
    with tempfile.TemporaryDirectory(prefix="wr-codex-") as tmp:
        out_file = os.path.join(tmp, "last-message.md")
        args = codex_args(cfg, prompt, out_file, edit=edit)
        args[0] = binary
        printed = _run_piped(cfg, args, "codex")
        try:
            with open(out_file, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except FileNotFoundError:
            text = printed  # an older codex without --output-last-message: take what it printed
    return _require_text("Codex", clean_output(text), "Check that `codex exec \"say hi\"` works and is signed in.")


def ask(cfg: Config, agent: str, prompt: str, *, edit: bool = False) -> str:
    """Ask one agent ("claude", "gemini" or "codex"). Read-only unless edit=True."""
    if agent == "claude":
        return ask_claude(cfg, prompt, edit=edit)
    if agent == "codex":
        return ask_codex(cfg, prompt, edit=edit)
    if agent == "gemini":
        if edit:
            raise AgentError("Gemini (agy) can't be asked to edit files: make Claude or Codex the lead.")
        return ask_gemini(cfg, prompt)
    raise AgentError(f"unknown agent {agent!r}")
