"""`wr` — command-line entry point for the writers' room."""

from __future__ import annotations

import argparse
import signal
import sys
import threading

from wroom import __version__
from wroom.agents import AgentError
from wroom.config import Config, ConfigError, find_home
from wroom.decisions import DecisionError
from wroom.export import ExportError
from wroom.home import ProjectError
from wroom.languages import LanguageError
from wroom.questions import QuestionError
from wroom.session import SessionNotFound
from wroom.speech import SpeechError


# --- homes and projects ------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    from pathlib import Path
    from wroom.home import init_home
    home, created = init_home(Path(args.folder))
    if created:
        print(f"Created a writers' room in {home}")
    else:
        print(f"{home} is already a writers' room; added anything that was missing.")
    print("\nNext:")
    print('  wr new "My story"          start a project (a folder in projects/)')
    print("  wr webui --set-password    choose the web UI's login, then: wr webui")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    from wroom.home import new_project
    home = find_home()
    langs = [code.strip() for part in args.translate for code in part.split(",") if code.strip()]
    dest = new_project(home, args.name, args.slug, translations=langs, lead=args.lead, critic=args.critic,
                       kind=args.type)
    slug = dest.name
    print(f"Created projects/{slug}/ for {args.name.strip()!r}.")
    print(f"\nNext: fill in projects/{slug}/BRIEF.md (both agents read it every turn), then:")
    print(f'  wr session "Core premise and central conflict" 3 -p {slug}')
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from pathlib import Path
    from wroom.home import import_project
    home = find_home()
    dest = import_project(home, Path(args.folder), args.name, args.slug)
    print(f"Copied {Path(args.folder).expanduser().resolve()} into projects/{dest.name}/.")
    print("The original folder is untouched: delete it once you are happy with the copy.")
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    from wroom.config import find_project
    from wroom.home import projects
    home = find_home()
    found = projects(home)
    if not found:
        print(f'No projects in {home} yet. Start one with:  wr new "My story"')
        return 0
    try:
        current = find_project(home, None)
    except ConfigError:
        current = None
    width = max(len(p.slug) for p in found)
    for p in found:
        mark = "*" if p.slug == current else " "
        print(f"{mark} {p.slug:<{width}}  {p.name}  ·  {p.sessions} session(s), {p.decisions} decision(s)")
    return 0


def cmd_upgrade(args: argparse.Namespace) -> int:
    from wroom.upgrade import current, upgrade
    home = find_home()
    done = upgrade(home, dry_run=args.dry_run)
    if not done:
        print(f"{home} and its projects are up to date (format {current()}).")
        return 0
    print("\n".join(done))
    print("\nRun without --dry-run to make these changes." if args.dry_run else "\nUp to date.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from wroom.doctor import doctor
    report = doctor(live=args.live)
    print(report.text())
    return 1 if report.failed else 0


def cmd_jobs(args: argparse.Namespace) -> int:
    import time
    from wroom.joblog import JobLog, outcome
    log = JobLog(find_home())
    jobs = log.history(args.project, limit=max(args.n, args.log or 0))
    if args.log:
        if args.log > len(jobs):
            return _error(f"there is no job {args.log} (wr jobs lists them, newest = 1)")
        p = log.path(jobs[args.log - 1].get("log") or "")
        if not p:
            return _error("that job's log is gone (only the newest ones are kept)")
        sys.stdout.write(p.read_text(encoding="utf-8", errors="replace"))
        return 0
    if not jobs:
        print("No finished web UI jobs yet." + (f" (project {args.project})" if args.project else ""))
        return 0
    for i, e in enumerate(jobs[:args.n], 1):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("started") or 0))
        secs = round((e.get("ended") or 0) - (e.get("started") or 0))
        took = f"{secs} s" if secs < 90 else f"{round(secs / 60)} min"
        print(f"{i:>3}  {when}  {e.get('project', '?')}  {e.get('label') or e.get('kind')}  ·  {outcome(e)}, {took}")
    print("\nA job's output:  wr jobs --log <number>")
    return 0


# --- commands ----------------------------------------------------------------------------------

def cmd_session(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.discussion import run_session
    path = run_session(cfg, args.topic, args.rounds, critic_first=args.critic_first)
    args.commit_message = f"session {path.stem}"
    return 0


def cmd_resume(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import session
    from wroom.discussion import resume_session
    path = resume_session(cfg, session.resolve(args.file, cfg.project_dir), args.rounds, args.note)
    args.commit_message = f"session {path.stem} continued"
    return 0


def cmd_approve(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import session
    from wroom.decisions import approve_interactive
    added = approve_interactive(cfg, session.resolve(args.file, cfg.project_dir))
    args.commit_message = f"{', '.join(added)} locked" if added else "decisions"
    return 0


def cmd_decisions(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import decisions
    if args.action == "list":
        found = decisions.parse_decisions(cfg.decisions_file.read_text(encoding="utf-8")
                                          if cfg.decisions_file.exists() else "")
        shown = found if args.all else [d for d in found if d.status == "active"]
        if not shown:
            print("No decisions in force yet." if found else "No decisions yet. Lock some with: wr approve")
        for d in shown:
            mark = "" if d.status == "active" else \
                f"  [{'superseded by ' + d.superseded_by if d.superseded_by else 'revoked'} {d.changed}]"
            print(f"{d.id}  {d.text}{mark}")
        hidden = len(found) - len(shown)
        if hidden:
            print(f"\n({hidden} revoked or superseded; wr decisions --all lists them)")
        return 0
    if not args.id:
        return _error(f"wr decisions {args.action} needs a decision id, e.g. D-004")
    if args.action == "revoke":
        did = decisions.revoke_decision(cfg, args.id)
        args.commit_message = f"{did} revoked"
        print(f"{did} revoked. Next: wr bible   (so the bible drops it)")
        return 0
    if not args.text:
        return _error('wr decisions supersede needs the new text: wr decisions supersede D-004 "…"')
    new = decisions.supersede_decision(cfg, args.id, args.text)
    args.commit_message = f"{new} supersedes {args.id.strip().upper()}"
    print(f"{new} supersedes {args.id.strip().upper()}. Next: wr bible")
    return 0


def cmd_questions(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import questions
    if args.action == "list":
        found = questions.read_questions(cfg)
        shown = found if args.all else [q for q in found if q.status == "open"]
        if not shown:
            print("No open questions." if found else "No questions yet: they come from each session's synthesis.")
        source = None
        for q in shown:
            if q.source != source:
                source = q.source
                print(f"\nFrom {source or 'no session'}:")
            print(f"  {q.id:>3}. {q.text}")
            if q.status != "open":
                print(f"       → {q.status} {q.date}{': ' + q.answer if q.answer else ''}")
        return 0
    if not args.id or not args.id.isdigit():
        return _error(f"wr questions {args.action} needs a question number (see: wr questions)")
    if args.action == "dismiss":
        questions.dismiss_question(cfg, int(args.id))
        args.commit_message = f"question {args.id} dismissed"
        print(f"Question {args.id} dismissed.")
        return 0
    answer = args.text
    if not answer and not sys.stdin.isatty():
        answer = sys.stdin.read()
    questions.answer_question(cfg, int(args.id), answer or "")
    args.commit_message = f"question {args.id} answered"
    print(f"Question {args.id} answered (recorded in OPEN_QUESTIONS.md). To tell the room: wr resume <session> 1 \"…\"")
    return 0


def cmd_next(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.dashboard import dashboard
    d = dashboard(cfg)
    hints = {"brief": "edit BRIEF.md (or: wr webui)", "proposals": "wr approve", "questions": "wr questions",
             "bible": "wr bible"}
    if d["steps"]:
        first, *rest = d["steps"]
        print(f"Next: {first['text']}")
        print(f"      → {hints.get(first['kind']) or 'wr session ' + repr(first.get('topic', '')) + ' 3'}")
        for s in rest:
            print(f"Then: {s['text']}")
    else:
        print("Nothing waiting: pick a topic of your own (wr session \"…\" 3).")
    print(f"\nBrief {d['brief']['filled']}/{d['brief']['total']} · {d['sessions']} session(s) · "
          f"{d['decisions']} decision(s) · {d['questions']} open question(s)")
    print(f"Topic plan ({d['type']['name']}):")
    for t in d["plan"]:
        print(f"  [{'x' if t['sessions'] else ' '}] {t['title']}")
    return 0


def cmd_bible(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.bible import update_bible
    update_bible(cfg, args.focus, review=not args.no_review)
    args.commit_message = "bible updated" + (f" ({args.focus})" if args.focus else "")
    return 0


def cmd_review(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.bible import review_bible
    review_bible(cfg)
    args.commit_message = "bible reviewed"
    return 0


def cmd_ask(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.bible import ask
    question = args.question
    if not question and not sys.stdin.isatty():
        question = sys.stdin.read()
    print(ask(cfg, question or ""))
    return 0


def cmd_translate(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import session
    from wroom.translate import target_languages, translate_session
    langs = target_languages(cfg, args.lang)
    src = session.english_source(session.resolve(args.file, cfg.project_dir))
    for lang in langs:
        out = translate_session(cfg, src, lang, fresh=args.fresh)
        print(f"Saved: discussion/{out.name}")
    args.commit_message = f"{src.stem} translated ({', '.join(lang.code for lang in langs)})"
    return 0


def cmd_export(args: argparse.Namespace, cfg: Config) -> int:
    from pathlib import Path
    from wroom.export import DEFAULT_FORMATS, FORMATS, export
    formats = [f.strip() for part in args.format for f in part.split(",") if f.strip()] or list(DEFAULT_FORMATS)
    if "all" in formats:
        formats = [f for f in FORMATS if f != "pdf"] + [f for f in formats if f == "pdf"]
    parts = tuple(p.strip() for p in args.parts.split(",") if p.strip())
    book, made = export(cfg, tuple(formats), parts, Path(args.output) if args.output else None,
                        include_empty=args.include_empty)
    print(f"{book.title}: {len(book.chapters)} chapter(s)")
    for p in made:
        print(f"  {p}")
    if book.skipped:
        print(f"Left out {len(book.skipped)} bible chapter(s) still entirely TBD (--include-empty keeps them): "
              + ", ".join(Path(s).stem for s in book.skipped))
    if "html" in formats:
        print("PDF: open the .html in a browser, print it and choose Save as PDF.")
    return 0


def cmd_listen(args: argparse.Namespace, cfg: Config) -> int:
    from wroom import session, speech
    src = session.resolve(args.file, cfg.project_dir)
    langs = speech.audio_languages(cfg, args.lang)
    made = speech.listen(cfg, src, langs, args.engine, summary=args.summary, sample=args.sample)
    if args.play:
        speech.play(speech.starting_at(made, args.start))
    return 0


def cmd_compare_voices(args: argparse.Namespace, cfg: Config) -> int:
    args.engine, args.summary, args.sample, args.play, args.start = "all", True, True, True, 1
    return cmd_listen(args, cfg)


def cmd_setup_tts(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.tts_setup import setup_tts
    return 0 if setup_tts(cfg, args.voices or None, check=not args.no_check) else 1


def cmd_webui(args: argparse.Namespace, cfg: Config) -> int:
    from wroom.webui import AccountError, serve
    if args.set_password:
        from wroom.webui.auth import set_password_interactive
        try:
            account = set_password_interactive(cfg.webui_auth_file)
        except AccountError as e:
            return _error(str(e))
        print(f"Saved the web UI account {account.user!r} in {cfg.webui_auth_file.name}. "
              "Restart a running web UI to use it.")
        return 0
    return serve(cfg, args.host, args.port)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wr", description="Writers' room: two AI agents discuss, you decide.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>", required=True)

    # commands that work on one project take -p; the others only need the home (or nothing)
    proj = argparse.ArgumentParser(add_help=False)
    proj.add_argument("-p", "--project", metavar="NAME",
                      help="the project (its folder in projects/); default: WR_PROJECT, the project "
                           "you are in, or the only one")

    s = sub.add_parser("init", help="make a folder a writers' room (default: this folder)")
    s.add_argument("folder", nargs="?", default=".", help="the folder to make a writers' room (default: this one)")
    s.set_defaults(func=cmd_init, config=False)

    s = sub.add_parser("new", help="start a new project in projects/")
    s.add_argument("name", help='the story\'s name, e.g. "The Lantern Coast"')
    s.add_argument("--slug", help="its folder name (default: made from the name)")
    s.add_argument("--translate", action="append", default=[], metavar="LANG",
                   help="also translate every session into this language, e.g. --translate tr "
                        "(repeat it, or give a list: tr,de; default: English only)")
    s.add_argument("--lead", default="claude", help="the agent that writes and edits the bible: claude (default) or codex")
    s.add_argument("--critic", default="gemini", help="the agent that critiques: gemini (default), claude or codex")
    s.add_argument("--type", default="game", help="what kind of story; it chooses the brief's sections (only: game)")
    s.set_defaults(func=cmd_new, config=False)

    s = sub.add_parser("import", help="copy an existing project folder (e.g. from another writers' room) in as a project")
    s.add_argument("folder", help="the project folder to copy in (it is left untouched)")
    s.add_argument("--name", help="the project's name (default: the folder's name)")
    s.add_argument("--slug", help="its folder name in projects/ (default: made from the name)")
    s.set_defaults(func=cmd_import, config=False)

    s = sub.add_parser("projects", help="list the projects in this writers' room")
    s.set_defaults(func=cmd_projects, config=False)

    s = sub.add_parser("upgrade", help="bring this writers' room and its projects up to the current format")
    s.add_argument("--dry-run", action="store_true", help="only say what would change")
    s.set_defaults(func=cmd_upgrade, config=False)

    s = sub.add_parser("doctor", help="check the home, the projects, the agent CLIs, speech and the web UI login")
    s.add_argument("--live", action="store_true",
                   help="also send each agent in use one short prompt (shows it is signed in)")
    s.set_defaults(func=cmd_doctor, config=False)

    s = sub.add_parser("jobs", help="the web UI's finished jobs, newest first, or one job's output")
    s.add_argument("-p", "--project", metavar="NAME", help="only this project's jobs")
    s.add_argument("-n", type=int, default=20, help="how many to list (default 20)")
    s.add_argument("--log", type=int, metavar="N", help="print the output of job N (as listed; 1 = newest)")
    s.set_defaults(func=cmd_jobs, config=False)

    s = sub.add_parser("session", parents=[proj], help="start a new discussion session")
    s.add_argument("topic", help='what to discuss, e.g. "Core premise and central conflict"')
    s.add_argument("rounds", nargs="?", type=int, default=3, help="rounds; each is one turn per agent (default 3)")
    s.add_argument("--critic-first", action="store_true",
                   help="let the critic (Gemini by default) open the discussion")
    s.set_defaults(func=cmd_session, commit="session")

    s = sub.add_parser("resume", parents=[proj], help="continue a session, optionally with a showrunner note")
    s.add_argument("file", help="session file: name.md, discussion/name.md, or 'latest'")
    s.add_argument("rounds", nargs="?", type=int, default=2, help="more rounds (default 2)")
    s.add_argument("note", nargs="?", default="", help="your answer or direction, shown to both agents")
    s.set_defaults(func=cmd_resume, commit="session")

    s = sub.add_parser("approve", parents=[proj], help="lock proposed decisions from a session into DECISIONS.md")
    s.add_argument("file", nargs="?", help="session file (default: newest)")
    s.set_defaults(func=cmd_approve, commit="decision")

    s = sub.add_parser("next", parents=[proj], help="where the project stands, and the next step to take")
    s.set_defaults(func=cmd_next)

    s = sub.add_parser("decisions", parents=[proj], help="list decisions, or revoke or supersede one")
    s.add_argument("action", nargs="?", choices=["list", "revoke", "supersede"], default="list")
    s.add_argument("id", nargs="?", help="the decision, e.g. D-004")
    s.add_argument("text", nargs="?", help="supersede: the new decision's text")
    s.add_argument("--all", action="store_true", help="list revoked and superseded ones too")
    s.set_defaults(func=cmd_decisions, commit="decision")

    s = sub.add_parser("questions", parents=[proj], help="list the open questions, or answer or dismiss one")
    s.add_argument("action", nargs="?", choices=["list", "answer", "dismiss"], default="list")
    s.add_argument("id", nargs="?", help="the question's number, as listed")
    s.add_argument("text", nargs="?", help="answer: your answer (default: read from stdin)")
    s.add_argument("--all", action="store_true", help="list answered and dismissed ones too")
    s.set_defaults(func=cmd_questions, commit="decision")

    s = sub.add_parser("bible", parents=[proj], help="the lead updates bible/ from DECISIONS.md, then the critic reviews it")
    s.add_argument("focus", nargs="?", default="", help='only this part of the bible, e.g. "only characters"')
    s.add_argument("--no-review", action="store_true", help="skip the critic's review afterwards")
    s.set_defaults(func=cmd_bible, commit="session")

    s = sub.add_parser("review", parents=[proj], help="the critic reviews the bible and writes a report session")
    s.set_defaults(func=cmd_review, commit="session")

    s = sub.add_parser("ask", parents=[proj], help="one-shot question to the critic (reads stdin if no question given)")
    s.add_argument("question", nargs="?", help="the question (default: read from stdin)")
    s.set_defaults(func=cmd_ask)

    s = sub.add_parser("translate", parents=[proj],
                       help="translate a session into the project's languages (<name>.<lang>.md)")
    s.add_argument("file", nargs="?", help="default: newest session")
    s.add_argument("--lang", help="only this language (default: every language in project.toml)")
    s.add_argument("--fresh", action="store_true",
                   help="translate every part again (default: only the parts not translated yet)")
    s.set_defaults(func=cmd_translate, commit="session")

    s = sub.add_parser("export", parents=[proj],
                       help="the project as one document: Markdown, print-ready HTML, EPUB (PDF with pandoc)")
    s.add_argument("--format", action="append", default=[], metavar="FMT",
                   help="md, html, epub, pdf or all (comma-separated or repeated; default md,html,epub; "
                        "all leaves out pdf unless named)")
    s.add_argument("--parts", default="bible,story,decisions",
                   help="what goes in, in this order: brief, bible, story, decisions (default bible,story,decisions)")
    s.add_argument("-o", "--output", metavar="FOLDER", help="where to write (default: exports/<project>/ in the room)")
    s.add_argument("--include-empty", action="store_true", help="keep bible chapters that are still entirely TBD")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("listen", parents=[proj], help="turn a session into audio, a clip per turn (only the new ones)")
    s.add_argument("file", nargs="?", help="default: newest session")
    s.add_argument("--lang", default="all", help="en, one of the project's languages, or all (default)")
    s.add_argument("--engine", choices=["auto", "edge", "piper", "all"], default="auto")
    s.add_argument("--summary", action="store_true", help="only the final synthesis")
    s.add_argument("--sample", action="store_true", help="only the first ~150 words")
    s.add_argument("--play", action="store_true", help="play what was made")
    s.add_argument("--from", dest="start", type=int, default=1, metavar="N",
                   help="with --play: start at part N (the clips' numbers)")
    s.set_defaults(func=cmd_listen)

    s = sub.add_parser("compare-voices", parents=[proj], help="same short passage with every engine, then play")
    s.add_argument("file", nargs="?", help="default: newest session")
    s.add_argument("--lang", default="all", help="en, one of the project's languages, or all (default)")
    s.set_defaults(func=cmd_compare_voices)

    s = sub.add_parser("setup-tts", parents=[proj], help="download Piper voices (resumable) and check both engines")
    s.add_argument("voices", nargs="*", help="Piper voice names (default: the project's languages' voices)")
    s.add_argument("--no-check", action="store_true", help="skip the test sentence with each engine")
    s.set_defaults(func=cmd_setup_tts)

    s = sub.add_parser("webui", parents=[proj], help="serve the web UI for every project in this writers' room")
    s.add_argument("--host", help="address to bind (default: WEBUI_HOST or 0.0.0.0)")
    s.add_argument("--port", type=int, help="port (default: WEBUI_PORT or 8787)")
    # -p: the project a browser opens first
    s.add_argument("--set-password", action="store_true",
                   help="set the web UI's username and password (asked for, then saved hashed in .webui-auth)")
    s.set_defaults(func=cmd_webui)

    return p


def _error(msg: str) -> int:
    print(f"error: {msg}", file=sys.stderr)
    return 1


def _note_outdated(cfg: Config) -> None:
    from wroom.upgrade import outdated
    old = outdated(cfg.home)
    if old:
        print(f"note: {', '.join(old)} {'uses' if len(old) == 1 else 'use'} an older format: run wr upgrade",
              file=sys.stderr)


def _exit_on_sigterm(signum, frame) -> None:
    # Turn SIGTERM (the web UI's Stop) into SystemExit, so `finally` blocks run and kill the agents
    # we started: agy runs in its own session under a pty, out of reach of a process-group kill.
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "file", None) == "latest":
        args.file = None
    on_main = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGTERM, _exit_on_sigterm) if on_main else None
    try:
        if getattr(args, "config", True) is False:
            return args.func(args)
        cfg = Config.from_env(project=getattr(args, "project", None))
        _note_outdated(cfg)
        code = args.func(args, cfg)
        if code == 0 and getattr(args, "commit", None) and not (args.command == "decisions" and args.action == "list") \
                and not (args.command == "questions" and args.action == "list"):
            from wroom.gitcommit import commit
            note = commit(cfg, args.commit, getattr(args, "commit_message", None) or f"wr {args.command}")
            if note:
                print(note, file=sys.stderr)
        return code
    except (ExportError, ConfigError, ProjectError, LanguageError, AgentError, DecisionError, QuestionError, SessionNotFound, SpeechError, ValueError) as e:
        return _error(str(e))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    finally:
        if on_main:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    sys.exit(main())
