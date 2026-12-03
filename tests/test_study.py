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


# ---- your own topics and several plans -----------------------------------------------------------------------


@pytest.fixture
def lib(cfg, tmp_path):
    from veda import db
    from veda.productivity.study import StudyTopics
    db.init_db(cfg["paths"]["db_file"])
    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "gate.json").write_text(json.dumps({"plan": "GATE preparation", "days": [
        {"day": 1, "date": "2026-12-01", "weekday": "Tuesday", "week": 1, "off": False, "focus": "maths",
         "tasks": [{"time": "08:00-09:00", "track": "Maths", "task": "limits", "done": False}]}]}), encoding="utf-8")
    main = make_plan(tmp_path)
    topics = StudyTopics(cfg["paths"]["db_file"])
    plan = StudyPlan(main, today=lambda: date(2026, 12, 1), now=lambda: datetime(2026, 12, 1, 10, 0), topics=topics,
                     plans_dir=plans, db_path=cfg["paths"]["db_file"])
    return StudyActions(plan, focus=lambda m: f"timer {m}")


def test_minutes_phrases():
    from veda.productivity.study import parse_minutes
    assert [parse_minutes(t) for t in ("1 hour daily", "45 minutes", "half an hour", "2 hrs", "an hour and a half", "x")] \
        == [60, 45, 30, 120, 90, 30]


def test_add_topic_shows_up_as_its_own_task_and_can_be_ticked(lib):
    text, data = lib.add_topic("add a study topic: system design interviews, 1 hour daily")
    assert "system design interviews" in text and data["topic"]["minutes"] == 60
    st = lib.plan.state()
    extra = [t for t in st["tasks"] if t.get("extra")]
    assert len(extra) == 1 and extra[0]["track"] == "system design interviews" and st["day"]["total"] == 4
    assert lib.tick("2026-12-01", extra[0]["index"], True)
    assert lib.plan.state()["day"]["done"] == 1
    assert lib.tick("2026-12-01", 1999, True) is False  # no such topic


def test_adding_the_same_topic_updates_it_and_remove_works(lib):
    lib.add_topic("add chess to my study topics for 30 minutes")
    lib.add_topic("add chess to my study topics for 45 minutes")
    assert [t["minutes"] for t in lib.plan.topics.list()] == [45]
    assert "Removed chess" in lib.remove_topic("remove the study topic chess")[0]
    assert "couldn't find" in lib.remove_topic("remove the study topic chess")[0]


def test_topic_done_when_everything_else_is_finished(lib):
    lib.add_topic("add chess to my study topics for 30 minutes")
    for _ in range(4):
        lib.done()
    assert "everything for today" in lib.done()[0] or "nothing to tick" in lib.done()[0]


def test_several_plans_list_and_switch_and_remember(lib, cfg):
    names = [p["name"] for p in lib.plan.plans()]
    assert names == ["plan", "gate"]
    assert "2 study plans" in lib.list_plans()[0]
    assert "Switched to GATE preparation" in lib.switch_plan("switch to my GATE plan")[0]
    assert lib.plan.state()["plan"] == "GATE preparation"
    again = StudyPlan(lib.plan.main_path, plans_dir=lib.plan.plans_dir, db_path=cfg["paths"]["db_file"])
    assert again.state()["plan"] == "GATE preparation"  # remembered after a restart
    assert "don't have a plan like that" in lib.switch_plan("switch to the cooking plan")[0]


@pytest.mark.parametrize("text,intent", [
    ("add a study topic: chess, 30 minutes", "study_topic_add"), ("remove the study topic chess", "study_topic_remove"),
    ("what are my study topics", "study_topics"), ("list my study plans", "study_plans"),
    ("switch to my GATE plan", "study_switch"), ("add topics transformers, RAG to GATE", "prep_add_topics"),
])
def test_topic_and_plan_phrases(text, intent):
    assert route(text).name == intent


def test_look_back_at_past_days_and_catch_up(tmp_path):
    p = plan_at(tmp_path, today="2026-12-02")  # day 1 is behind us
    p.set_done("2026-12-01", 0, True)
    st = p.state()
    days = {t["date"]: t for t in st["timeline"]}
    assert days["2026-12-01"]["status"] == "partial" and days["2026-12-01"]["done"] == 1
    assert days["2026-12-02"]["status"] == "today" and "2026-12-06" not in days  # rest days are not listed
    assert [b["task"] for b in st["behind"]] == ["DNS", "live session"] and st["behind"][0]["date"] == "2026-12-01"
    old = p.state("2026-12-01")  # open the past day: its undone tasks show as missed and can still be ticked
    assert old["viewing"] and old["day"]["date"] == "2026-12-01"
    assert [t["state"] for t in old["tasks"]] == ["done", "missed", "missed"]
    p.set_done("2026-12-01", 1, True)
    assert len(p.state()["behind"]) == 1
    assert p.set_day_done("2026-12-01", True) == 3 and p.state()["behind"] == []
    assert p.state()["timeline"][0]["status"] == "done"
    assert p.set_day_done("2030-01-01") is None


def test_missed_by_voice(tmp_path):
    p = plan_at(tmp_path, today="2026-12-02")
    text, _ = StudyActions(p).missed()
    assert text.startswith("3 tasks are left from 1 earlier day") and "DSA" in text
    p.set_day_done("2026-12-01")
    assert "all caught up" in StudyActions(p).missed()[0]
    for q in ("what did I miss", "what have i missed in my study plan", "am i behind", "show missed topics"):
        assert route(q).name == "study_missed", q
