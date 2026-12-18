"""Locking decisions: numbering, duplicates, the line format, and wr approve's y/e/n/q flow."""

from __future__ import annotations

from datetime import datetime

import pytest

from conftest import SESSION
from wroom import session
from wroom.decisions import DecisionError, approve_interactive, lock_decision, next_id

NOW = datetime(2026, 12, 17, 10, 0)


def test_the_commented_example_does_not_count(config):
    text = config.decisions_file.read_text()
    assert "**D-001**" in text  # the example inside <!-- -->
    assert next_id(text) == "D-001"


def test_next_id_is_the_highest_plus_one():
    text = "- **D-002** · a · x · (y)\n- **D-010** · b · x · (y)\n  - **D-099** indented, not counted\n"
    assert next_id(text) == "D-011"
    assert next_id("- **D-999** · x\n") == "D-1000"


def test_lock_decision_line_format(config):
    before = config.decisions_file.read_text()
    did = lock_decision(config, "  The valley has   three states. ", f"discussion/{SESSION}", now=NOW)
    assert did == "D-001"
    assert config.decisions_file.read_text() == before + (
        f"- **D-001** · 2026-12-17 · The valley has three states. · (discussion/{SESSION})\n")
    assert lock_decision(config, "Second.", SESSION, now=NOW) == "D-002"


def test_duplicates_and_empty_text_are_refused(config):
    lock_decision(config, "Same text.", SESSION)
    with pytest.raises(DecisionError, match="already locked"):
        lock_decision(config, "Same   text.", SESSION)
    with pytest.raises(DecisionError, match="empty"):
        lock_decision(config, "   ", SESSION)


def test_missing_final_newline_is_repaired(config):
    config.decisions_file.write_text("# Locked Decisions\n- **D-004** · 2026-01-01 · Old. · (discussion/a.md)")
    assert lock_decision(config, "New.", SESSION, now=NOW) == "D-005"
    assert config.decisions_file.read_text().splitlines()[-1] == \
        f"- **D-005** · 2026-12-17 · New. · (discussion/{SESSION})"


# --- the interactive flow ----------------------------------------------------------------------

def scripted(*answers):
    it = iter(answers)

    def ask(prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return ask


def proposals(config):
    return session.read_synthesis(config.discussion / SESSION).proposals


def test_approve_y_e_n_q(config):
    out = []
    added = approve_interactive(config, config.discussion / SESSION,
                                ask=scripted("y", "n", "e", "My own wording.", "q"), say=out.append)
    assert added == ["D-001", "D-002"]
    lines = [l for l in config.decisions_file.read_text().splitlines() if l.startswith("- **D-")]
    first = proposals(config)[0]
    assert lines[0].endswith(f"· {first} · (discussion/{SESSION})")
    assert "· My own wording. ·" in lines[1]
    assert "\n2 decision(s) added to DECISIONS.md." in out and "Next: wr bible" in out[-1]


def test_approve_skips_what_is_already_locked(config):
    first = proposals(config)[0]
    lock_decision(config, first, SESSION)
    out = []
    added = approve_interactive(config, config.discussion / SESSION, ask=scripted("y", "q"), say=out.append)
    assert added == []
    assert any("already locked" in line for line in out)


def test_approve_stops_at_end_of_input(config):
    assert approve_interactive(config, config.discussion / SESSION, ask=scripted("y"), say=lambda s: None) == ["D-001"]


def test_approve_without_proposals(config):
    p = session.create_session(config.discussion, "Empty", 1, "claude")
    with pytest.raises(DecisionError, match="No 'PROPOSED:' lines"):
        approve_interactive(config, p, ask=scripted(), say=lambda s: None)


def test_wr_approve_uses_the_newest_session_and_stdin(run_wr, project_dir):
    r = run_wr("approve", stdin="y\nn\n")  # then end of input
    assert r.code == 0, r.err
    assert "1 decision(s) added" in r.out
    assert f"(discussion/{SESSION})" in (project_dir / "DECISIONS.md").read_text()


# --- revoking and superseding --------------------------------------------------------------------

LATER = datetime(2026, 12, 20, 9, 0)


def _three(config):
    for text in ("The Bell is tragic.", "Camera: top-down.", "Shards of 64."):
        lock_decision(config, text, SESSION, now=NOW)


def test_revoke_strikes_the_line_and_keeps_it(config):
    from wroom.decisions import parse_decisions, revoke_decision
    _three(config)
    before = config.decisions_file.read_text()
    assert revoke_decision(config, " d-002 ", now=LATER) == "D-002"
    after = config.decisions_file.read_text()
    assert after == before.replace(
        f"- **D-002** · 2026-12-17 · Camera: top-down. · (discussion/{SESSION})\n",
        f"- **D-002** · 2026-12-17 · ~~Camera: top-down.~~ · (discussion/{SESSION}) · REVOKED 2026-12-20\n")
    d = {x.id: x for x in parse_decisions(after)}
    assert (d["D-002"].status, d["D-002"].text, d["D-002"].changed) == ("revoked", "Camera: top-down.", "2026-12-20")
    assert d["D-001"].status == d["D-003"].status == "active"
    assert next_id(after) == "D-004"  # numbers are never reused
    lock_decision(config, "Camera: top-down.", SESSION)  # a revoked decision can be locked again later


def test_supersede_marks_the_old_and_appends_the_new(config):
    from wroom.decisions import is_locked, parse_decisions, supersede_decision
    _three(config)
    assert supersede_decision(config, "D-001", "The Bell is  tragic and redeemable.", now=LATER) == "D-004"
    text = config.decisions_file.read_text()
    assert f"- **D-001** · 2026-12-17 · ~~The Bell is tragic.~~ · (discussion/{SESSION}) · SUPERSEDED by D-004 2026-12-20\n" in text
    assert text.endswith("- **D-004** · 2026-12-20 · The Bell is tragic and redeemable. · (supersedes D-001)\n")
    d = {x.id: x for x in parse_decisions(text)}
    assert (d["D-001"].status, d["D-001"].superseded_by) == ("superseded", "D-004")
    assert (d["D-004"].status, d["D-004"].source) == ("active", "supersedes D-001")
    assert not is_locked(text, "The Bell is tragic.") and is_locked(text, "The Bell is tragic and redeemable.")


@pytest.mark.parametrize("call, error", [
    (lambda c, r, s: r(c, "D-009"), "no decision D-009"),
    (lambda c, r, s: r(c, "nine"), "not a decision id"),
    (lambda c, r, s: s(c, "D-001", "  "), "empty"),
    (lambda c, r, s: s(c, "D-001", "Camera: top-down."), "already locked"),  # the same as another in force
    (lambda c, r, s: s(c, "D-001", "The Bell is tragic."), "already locked"),   # no change
])
def test_revoke_and_supersede_refusals_change_nothing(config, call, error):
    from wroom.decisions import revoke_decision, supersede_decision
    _three(config)
    before = config.decisions_file.read_text()
    with pytest.raises(DecisionError, match=error):
        call(config, revoke_decision, supersede_decision)
    assert config.decisions_file.read_text() == before


def test_a_revoked_or_superseded_decision_cant_change_again(config):
    from wroom.decisions import revoke_decision, supersede_decision
    _three(config)
    revoke_decision(config, "D-001")
    supersede_decision(config, "D-002", "Camera: isometric.")
    for did in ("D-001", "D-002"):
        with pytest.raises(DecisionError, match="already"):
            revoke_decision(config, did)
        with pytest.raises(DecisionError, match="already"):
            supersede_decision(config, did, "Something new.")


def test_parse_keeps_dots_in_the_text_and_skips_other_lines():
    from wroom.decisions import parse_decisions
    text = ("# Locked\n\n<!--\n  e.g. **D-001** · x\n-->\n"
            "- **D-001** · 2026-12-16 · A · B · (discussion/a.md)\n"
            "- **D-002** · 2026-12-16 · no source\n")
    a, b = parse_decisions(text)
    assert (a.id, a.text, a.source) == ("D-001", "A · B", "discussion/a.md")
    assert (b.text, b.source, b.status) == ("no source", "", "active")


def test_cli_decisions(run_wr, project_dir):
    from wroom.config import Config
    cfg = Config.from_env(home=project_dir.parent.parent, project="lantern-coast")
    _three(cfg)
    r = run_wr("decisions", "revoke", "D-002")
    assert r.code == 0 and "D-002 revoked" in r.out
    r = run_wr("decisions", "supersede", "D-001", "The Bell is redeemable.")
    assert r.code == 0 and "D-004 supersedes D-001" in r.out
    r = run_wr("decisions")
    assert r.out.splitlines()[:2] == ["D-003  Shards of 64.", "D-004  The Bell is redeemable."]
    assert "2 revoked or superseded" in r.out
    assert "[superseded by D-004" in run_wr("decisions", "--all").out
    assert run_wr("decisions", "revoke").code == 1
    r = run_wr("decisions", "revoke", "D-002")
    assert r.code == 1 and "already revoked" in r.err


def test_prompts_say_struck_decisions_are_not_canon(config):
    from wroom import bible, discussion
    from wroom.decisions import CANON_NOTE
    for prompt in (discussion.turn_prompt(config, "Claude", 1, "discussion/x.md", "t"), discussion.synthesis_prompt(config, "x"),
                   bible.update_prompt(config), bible.review_prompt(config), bible.ask_prompt(config, "q")):
        assert CANON_NOTE in prompt
