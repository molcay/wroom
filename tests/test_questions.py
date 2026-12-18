"""Open questions: reading OPEN_QUESTIONS.md, answering and dismissing, and wr questions."""

from __future__ import annotations

from datetime import datetime

import pytest

from conftest import SESSION
from wroom import questions, session
from wroom.questions import QuestionError

NOW = datetime(2026, 12, 20, 9, 0)
SRC = f"discussion/{SESSION}"


def test_the_sample_file_reads_with_its_old_markers(config):
    qs = questions.read_questions(config)
    assert len(qs) == 9 and [q.id for q in qs] == list(range(1, 10))
    assert all(q.status == "open" and q.source == SRC for q in qs)
    assert qs[0].text.startswith("Is the tone a quiet melancholy")  # "- QUESTION:" is not part of the words


def test_answer_ticks_it_and_keeps_the_answer(config):
    before = config.open_questions_file.read_text()
    questions.answer_question(config, 2, "Small shards.\nBut a shared hub.", now=NOW)
    text = config.open_questions_file.read_text()
    assert text.count("- [x] ") == 1 and len(text.splitlines()) == len(before.splitlines()) + 2
    assert "\n  - Answer (2026-12-20): Small shards.\n    But a shared hub.\n" in text
    q = questions.read_questions(config)
    assert (q[1].status, q[1].answer, q[1].date) == ("answered", "Small shards.\nBut a shared hub.", "2026-12-20")
    assert [x.id for x in q] == list(range(1, 10))  # ids don't move
    questions.dismiss_question(config, 3, now=NOW)
    q = questions.read_questions(config)
    assert (q[2].status, q[2].date, q[2].answer) == ("dismissed", "2026-12-20", "")
    assert sum(x.status == "open" for x in q) == 7


def test_new_questions_append_after_answered_ones(config):
    questions.answer_question(config, 9, "Six months.")
    session.append_open_questions(config.open_questions_file, "discussion/new.md", ["QUESTION: Who is the villain?"])
    q = questions.read_questions(config)
    assert (q[-1].id, q[-1].source, q[-1].text, q[-1].status) == (10, "discussion/new.md", "Who is the villain?", "open")
    assert q[8].answer == "Six months."


@pytest.mark.parametrize("call, error", [
    (lambda c: questions.answer_question(c, 99, "x"), "no question 99"),
    (lambda c: questions.answer_question(c, 1, "  "), "empty"),
    (lambda c: questions.dismiss_question(c, 0), "no question 0"),
])
def test_refusals_change_nothing(config, call, error):
    before = config.open_questions_file.read_text()
    with pytest.raises(QuestionError, match=error):
        call(config)
    assert config.open_questions_file.read_text() == before


def test_a_closed_question_stays_closed(config):
    questions.dismiss_question(config, 1)
    with pytest.raises(QuestionError, match="already"):
        questions.answer_question(config, 1, "late")


def test_no_file_yet(config):
    config.open_questions_file.unlink()
    assert questions.read_questions(config) == []
    assert questions.record_answers(config, SRC, [("q", "a")]) == []
    with pytest.raises(QuestionError):
        questions.dismiss_question(config, 1)


def test_record_answers_matches_by_text_and_prefers_the_session(config):
    session.append_open_questions(config.open_questions_file, "discussion/other.md",
                                  ["Is local co-op (two keepers on one lamp) worth the extra work?"])
    camera = "QUESTION: Is local co-op (two keepers on one lamp) worth the extra work?"
    done = questions.record_answers(config, "discussion/other.md",
                                    [(camera, "Isometric."), ("Not a question we have", "x"), ("Who?", "  ")])
    assert done == [10]
    done = questions.record_answers(config, SRC, [(camera, "Isometric.")])
    assert done == [6]
    assert questions.record_answers(config, SRC, [(camera, "again")]) == []  # none left open


def test_answers_note():
    assert questions.answers_note([("QUESTION: Tone?", " Dark. "), ("Skip?", "")], " More. ") == \
        "Answers from the showrunner:\n- Q: Tone?\n  A: Dark.\n\nMore."
    assert questions.answers_note([], "Only a note") == "Only a note"
    assert questions.answers_note([], "") == ""


def test_cli_questions(run_wr):
    r = run_wr("questions")
    assert r.code == 0 and f"From {SRC}:" in r.out and "  1. Is the tone a quiet melancholy" in r.out
    r = run_wr("questions", "answer", "1", "Dark elegy.")
    assert r.code == 0 and "answered" in r.out
    r = run_wr("questions", "answer", "2", stdin="From stdin.\n")
    assert r.code == 0
    assert run_wr("questions", "dismiss", "3").code == 0
    r = run_wr("questions")
    assert "  1. " not in r.out and "  4. " in r.out
    r = run_wr("questions", "--all")
    assert "→ answered" in r.out and "Dark elegy." in r.out and "→ dismissed" in r.out
    r = run_wr("questions", "dismiss", "x")
    assert r.code == 1 and "number" in r.err
    r = run_wr("questions", "dismiss", "1")
    assert r.code == 1 and "already" in r.err
