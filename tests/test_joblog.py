"""Job logs on disk and the job history (.logs/ at the home's root)."""

from __future__ import annotations

import json

from wroom.joblog import JobLog, outcome


def _job(log: JobLog, kind: str, n: int, started: float, project: str = "lantern-coast", code: int = 0) -> str:
    name, f = log.open(kind, n, started)
    f.write(f"output of {n}\n")
    f.close()
    log.finish({"kind": kind, "label": f"{kind} {n}", "project": project, "file": None, "started": started,
                "ended": started + 3, "exit": code, "stopped": False, "log": name})
    return name


def test_history_is_newest_first_and_filters_by_project(tmp_path):
    log = JobLog(tmp_path)
    a = _job(log, "session", 1, 1_000_000.0)
    b = _job(log, "translate", 2, 1_000_010.0, project="other")
    assert [e["log"] for e in log.history()] == [b, a]
    assert [e["log"] for e in log.history("lantern-coast")] == [a]
    assert [e["log"] for e in log.history(limit=1)] == [b]
    assert log.path(a).read_text() == "output of 1\n"


def test_the_same_second_and_id_get_different_names(tmp_path):
    log = JobLog(tmp_path)
    assert _job(log, "session", 1, 1_000_000.0) != _job(log, "session", 1, 1_000_000.0)
    assert len(list(log.dir.glob("*.log"))) == 2


def test_only_the_newest_logs_are_kept(tmp_path):
    log = JobLog(tmp_path, keep=3)
    names = [_job(log, "session", n, 1_000_000.0 + 60 * n) for n in range(1, 6)]
    assert sorted(p.name for p in log.dir.glob("*.log")) == names[2:]
    assert [e["log"] for e in log.history()] == names[:1:-1]


def test_damaged_history_lines_are_skipped(tmp_path):
    log = JobLog(tmp_path)
    a = _job(log, "session", 1, 1_000_000.0)
    with open(log.history_file, "a") as f:
        f.write("not json\n[1, 2]\n")
    b = _job(log, "bible", 2, 1_000_100.0)
    assert [e["log"] for e in log.history()] == [b, a]
    assert all(json.loads(line) for line in log.history_file.read_text().splitlines()[:1])


def test_log_names_are_checked(tmp_path):
    log = JobLog(tmp_path)
    _job(log, "session", 1, 1_000_000.0)
    for bad in ("../wroom.toml", "history.jsonl", "x.log", ""):
        assert log.path(bad) is None


def test_an_unwritable_folder_doesnt_stop_the_job(tmp_path):
    (tmp_path / ".logs").write_text("a file where the folder should be")
    log = JobLog(tmp_path)
    name, f = log.open("session", 1, 1_000_000.0)
    assert name and f is None
    log.finish({"log": name, "exit": 0})  # no error either
    assert log.history() == []


def test_outcome():
    assert outcome({"exit": 0}) == "done"
    assert outcome({"exit": -15, "stopped": True}) == "stopped"
    assert outcome({"exit": 1}) == "failed (exit 1)"


def test_wr_jobs_lists_and_prints_a_log(run_wr, home):
    log = JobLog(home)
    _job(log, "session", 1, 1_000_000.0)
    _job(log, "translate", 2, 1_000_100.0, code=1)
    r = run_wr("jobs")
    assert r.code == 0
    lines = r.out.splitlines()
    assert "translate 2" in lines[0] and "failed (exit 1)" in lines[0] and "session 1" in lines[1]
    r = run_wr("jobs", "--log", "2")
    assert r.code == 0 and r.out == "output of 1\n"
    r = run_wr("jobs", "--log", "3")
    assert r.code == 1 and "no job 3" in r.err
    r = run_wr("jobs", "-p", "nope")
    assert r.code == 0 and "No finished" in r.out
