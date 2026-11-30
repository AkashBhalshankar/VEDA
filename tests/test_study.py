"""The study plan: today's schedule, picking the task to start, ticking off, and the voice commands."""

import json
from datetime import date, datetime

import pytest

from veda.agent.router import route
from veda.productivity.study import StudyActions, StudyPlan, parse_slot


def make_plan(tmp_path):
    days = []
    for n, (d, wd, off) in enumerate([("2026-12-01", "Tuesday", False), ("2026-12-02", "Wednesday", False),
                                      ("2026-12-06", "Sunday", True)], 1):
        tasks = [] if off else [
            {"time": "09:00-10:30", "track": "DSA", "task": f"arrays {n}", "done": False},
            {"time": "10:30-11:30", "track": "System design", "task": "DNS", "done": False},
            {"time": "14:00-16:00", "track": "GenAI", "task": "live session", "done": False}]
        days.append({"day": n, "date": d, "weekday": wd, "week": 1, "off": off, "focus": f"focus {n}", "tasks": tasks})
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"plan": "test plan", "start_date": "2026-12-01", "end_date": "2026-12-06",
                             "hours_per_day": 6, "days": days}), encoding="utf-8")
    return f


def plan_at(tmp_path, today="2026-12-01", at="10:00"):
    f = make_plan(tmp_path)
    y, m, d = (int(x) for x in today.split("-"))
    h, mi = (int(x) for x in at.split(":"))
    return StudyPlan(f, today=lambda: date(y, m, d), now=lambda: datetime(y, m, d, h, mi))


def test_slot_parsing():
    assert parse_slot("09:00-10:30") == (540, 630) and parse_slot("anytime") is None


def test_state_marks_the_current_slot_and_missed_ones(tmp_path):
    st = plan_at(tmp_path, at="10:45").state()
    assert [t["state"] for t in st["tasks"]] == ["missed", "now", "later"]
    assert st["next"]["track"] == "System design" and st["day"]["number"] == 1 and st["mode"] == "today"


def test_before_the_start_shows_day_one_as_upcoming(tmp_path):
    st = plan_at(tmp_path, today="2026-11-30").state()
    assert st["mode"] == "upcoming" and st["day"]["date"] == "2026-12-01"
    assert all(t["state"] == "later" for t in st["tasks"])


def test_rest_day_has_no_task_to_start(tmp_path):
    p = plan_at(tmp_path, today="2026-12-06")
    assert p.state()["day"]["off"] is True and p.pick() is None
    assert "rest day" in StudyActions(p).start()[0]


def test_ticking_off_writes_the_file_and_keeps_a_backup(tmp_path):
    p = plan_at(tmp_path)
    assert p.set_done("2026-12-01", 0, True)["done"] is True
    saved = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert saved["days"][0]["tasks"][0]["done"] is True and saved["days"][1]["tasks"][0]["done"] is False
    assert (tmp_path / "plan.json.bak").exists()
    assert p.state()["progress"]["done"] == 1
    assert p.set_done("2026-12-01", 99, True) is None and p.set_done("2030-01-01", 0, True) is None


def test_start_picks_the_slot_and_starts_a_timer(tmp_path):
    started = []
    a = StudyActions(plan_at(tmp_path, at="09:15"), focus=lambda m: started.append(m) or f"Timer {m}.")
    text, data = a.start()
    assert started == [90] and "DSA" in text and data["task"]["track"] == "DSA"


def test_done_ticks_the_current_task_and_names_the_next(tmp_path):
    p = plan_at(tmp_path, at="09:15")
    text, _ = StudyActions(p).done()
    assert "ticked off DSA" in text and "System design" in text
    assert p.state()["tasks"][0]["done"] is True


def test_today_and_status_wording(tmp_path):
    a = StudyActions(plan_at(tmp_path))
    assert "Day 1 of 3" in a.today()[0] and "3 of 3 tasks left" in a.today()[0]
    assert "0 of 6 study tasks done" in a.status()[0]


def test_missing_file_is_explained(tmp_path):
    a = StudyActions(StudyPlan(tmp_path / "nope.json"))
    assert "can't find your study plan" in a.today()[0] and a.plan.state()["loaded"] is False


@pytest.mark.parametrize("text,intent", [
    ("start studying", "study_start"), ("let's study", "study_start"), ("I want to start my study session", "study_start"),
    ("what's my study plan", "study_today"), ("what should I study today", "study_today"),
    ("mark this task done", "study_done"), ("mark the study session done", "study_done"), ("I finished the study task", "study_done"),
    ("how is my study plan going", "study_status"), ("study progress", "study_status"),
])
def test_voice_phrases(text, intent):
    got = route(text)
    assert (got.name if got else None) == intent


def test_study_mode_and_prep_phrases_still_work():
    assert route("start study mode").name == "mode_switch"
    assert route("what should I study next").name == "prep_next"


def test_without_a_plan_file_the_old_prep_tracker_answers(cfg, safety, tmp_path):
    from veda.agent.registry import Registry
    cfg["study"] = {"plan_file": tmp_path / "missing.json"}
    reg = Registry(cfg, safety, junk_env={})
    out = reg.call("study_today", {})
    assert "can't find your study plan" not in out.text  # the preparation tracker's own answer
