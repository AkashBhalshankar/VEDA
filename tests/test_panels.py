"""The data behind the HUD screens, and the HUD switching screens by itself."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_file
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.api import create_app
from veda.api.panels import SCREEN_FOR, SCREENS, screen_from_text


class NoLlm:
    def run(self, text, history=None):
        return "ok"


@pytest.fixture
def world(cfg, safety, tmp_path):
    cfg["paths"]["reports_dir"] = tmp_path / "reports"
    cfg["paths"]["reports_dir"].mkdir()
    cfg["junk"]["temp_dirs"] = [tmp_path / "Temp"]
    cfg["junk"]["downloads_dir"] = tmp_path / "none"
    cfg["scan"]["default_root"] = tmp_path
    reg = Registry(cfg, safety, junk_env={})
    assistant = Assistant(cfg, safety, reg, llm=NoLlm())
    app = create_app(assistant, allowed_hosts=("testserver", "127.0.0.1"))
    return assistant, TestClient(app), app


def test_screen_names_from_words():
    assert screen_from_text("show me the system screen") == "system"
    assert screen_from_text("open my day") == "day" and screen_from_text("go home") == "home"
    assert screen_from_text("bring up the dev panel") == "dev" and screen_from_text("the files page") == "files"
    assert screen_from_text("activity tab") == "activity" and screen_from_text("control screen") == "control"
    assert screen_from_text("the weather") is None and screen_from_text("") is None
    assert set(SCREEN_FOR.values()) <= set(SCREENS)


def test_every_screen_has_data_even_when_nothing_is_set_up(world):
    _, client, _ = world
    for name in SCREENS:
        r = client.get(f"/panel/{name}")
        assert r.status_code == 200 and isinstance(r.json(), dict), name
    assert client.get("/panel/nonsense").status_code == 404


def test_my_day_shows_reminders_todos_notes_money_study_and_focus(world):
    assistant, client, _ = world
    prod = assistant.registry.prod
    prod.set_reminder("remind me in 30 minutes to call the bank")
    prod.add_todo("buy milk")
    prod.add_note("idea: tea shop")
    prod.add_expense("spent 450 on lunch")
    prod.add_expense("spent 150 on taxi")
    prod.prep_add_goal("start preparing for GATE")
    prod.prep_add_topics("add topics transformers, rag to GATE")
    prod.prep_log("I studied transformers for 45 minutes")
    prod.focus("start", 25)
    day = client.get("/panel/day").json()
    assert day["reminders"][0]["text"] == "call the bank" and day["todos"][0]["text"] == "buy milk"
    assert day["notes"][0]["text"] == "idea: tea shop"
    assert day["expenses"]["week"] == 600 and day["expenses"]["month"] == 600 and day["expenses"]["latest"]
    assert day["prep"][0]["goal"]["name"].lower() == "gate" and day["prep"][0]["topics"] == 2
    assert day["prep"][0]["suggest"] and day["streak"] >= 1
    assert day["focus"]["phase"] == "work" and 0 < day["focus"]["remaining"] <= 25 * 60
    home = client.get("/panel/home").json()
    assert home["briefing"]["lines"] and home["todos"][0]["text"] == "buy milk" and home["reminders"]


def test_system_files_activity_control_and_dev(world, tmp_path):
    assistant, client, _ = world
    reports = tmp_path / "reports"
    (reports / "research-ev-scooters-20261130-1200.md").write_text("# Research: EV scooters\n\nbody", encoding="utf-8")
    (reports / "weekly-2026-11-30.md").write_text("# VEDA weekly report\n", encoding="utf-8")
    files = client.get("/panel/files").json()
    kinds = {r["kind"]: r for r in files["reports"]}
    assert kinds["research"]["title"] == "Research: EV scooters" and "weekly" in kinds and files["index"]["running"] is False
    system = client.get("/panel/system").json()
    assert system["processes"] and {"name", "pid", "memory"} <= set(system["processes"][0])
    activity = client.get("/panel/activity").json()
    assert activity["recent"] == [] and activity["pending"] == []
    ctl = client.get("/panel/control").json()
    assert ctl["persona"] == "jarvis" and ctl["muted"] is False and {m["name"] for m in ctl["modes"]} >= {"coding", "night"}
    assert [r["name"] for r in ctl["routines"]] == ["morning_briefing", "nightly_cleanup", "weekly_report"]
    assert ctl["routines"][0]["enabled"] is True and ctl["code_mode"] is False and ctl["stream_speech"] is True
    dev = client.get("/panel/dev").json()
    assert dev["projects"] == [] and dev["active"] is None and dev["brain"] == "qwen2.5:7b"


def test_activity_lists_pending_approvals_and_history(world, tmp_path):
    assistant, client, _ = world
    make_file(tmp_path / "Temp" / "a.tmp", 100, age_days=2)
    assistant.handle("clean junk", Session())  # a proposal waiting for a yes
    act = client.get("/panel/activity").json()
    assert len(act["pending"]) == 1 and act["pending"][0]["status"] == "proposed"
    assert client.get("/pending").json()[0]["id"] == act["pending"][0]["id"]
    assert act["recent"][0]["status"] == "proposed" and act["recent"][0]["tool"]
    assert client.get("/panel/home").json()["pending"][0]["id"] == act["pending"][0]["id"]


def test_dev_screen_shows_the_active_project(world, tmp_path):
    import subprocess

    assistant, client, _ = world
    proj = tmp_path / "myapp"
    proj.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "T"], ["config", "user.email", "t@e.com"],
                 ["config", "commit.gpgsign", "false"]):
        subprocess.run(["git", "-C", str(proj), *args], check=True, capture_output=True)
    (proj / "app.py").write_text("print(1)\n")
    subprocess.run(["git", "-C", str(proj), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(proj), "commit", "-q", "-m", "first commit"], check=True, capture_output=True)
    (proj / "new.txt").write_text("x")
    assistant.registry.dev.project_add(f"add project {proj}")
    dev = client.get("/panel/dev").json()
    assert dev["projects"][0]["name"] == "myapp" and dev["projects"][0]["active"] is True
    assert dev["active"]["git"]["branch"] == "main" and dev["active"]["git"]["changes"] == 1
    assert any("first commit" in c for c in dev["active"]["commits"])


# ---- the HUD follows the conversation ----------------------------------------------------------------------------


def test_answers_switch_the_hud_to_the_right_screen(world):
    assistant, client, app = world
    hub, s = app.state.hub, Session()
    assistant.handle("system health", s)
    assistant.handle("remind me in 5 minutes to stretch", s)
    assistant.handle("tell me a joke", s)  # not about a screen: no switch
    assistant.handle("show me the dev screen", s)
    events = [e for e in hub.since(0)[1] if e["type"] == "navigate"]
    assert [e["screen"] for e in events] == ["system", "day", "dev"]
    assistant.cfg["hud"]["auto_screen"] = False
    assistant.handle("what is eating my disk", s)
    assert len([e for e in hub.since(0)[1] if e["type"] == "navigate"]) == 3  # turned off: nothing new
    assert route("show me the system screen").name == "ui_show"


def test_a_proposal_does_not_yank_the_screen_away(world, tmp_path):
    assistant, _, app = world
    make_file(tmp_path / "Temp" / "a.tmp", 100, age_days=2)
    assistant.handle("clean junk", Session())
    events = app.state.hub.since(0)[1]
    assert not [e for e in events if e["type"] == "navigate"]  # the approval card shows instead
    assert [e["type"] for e in events] == ["proposal"]


def test_ui_show_tool_names_the_screen(world):
    assistant, _, app = world
    out = assistant.handle("take me to the files screen", Session())
    assert out.text == "Showing the files screen." and out.data == {"screen": "files"}
    assert assistant.handle("show me the weather screen", Session()).text.startswith("Which screen?")
    assert [e["screen"] for e in app.state.hub.since(0)[1] if e["type"] == "navigate"] == ["files"]
