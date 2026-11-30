"""Phase 8: routines, Windows security checks, modes, plugins, macros, Telegram bot."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from veda import db
from veda.agent.assistant import Assistant, Session, run_name
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.api.hub import Hub, Notifier
from veda.auto import winsec
from veda.auto.macros import Macros, macro_name
from veda.auto.modes import Modes, close_matching, norm
from veda.auto.plugins import load_plugins
from veda.auto.routines import Routines, parse_time, which_routine
from veda.auto.telegram import TelegramBot

# ---- routines -----------------------------------------------------------------------------------------


@pytest.fixture
def sent():
    return []


@pytest.fixture
def routines(cfg, sent):
    cfg["paths"]["reports_dir"] = Path(cfg["paths"]["data_dir"]) / "reports"
    Path(cfg["paths"]["db_file"]).parent.mkdir(parents=True, exist_ok=True)
    db.init_db(cfg["paths"]["db_file"])
    return Routines(
        cfg, deliver=lambda kind, text, data: sent.append((kind, text, data)),
        briefing=lambda: {"greeting": "Good morning, sir", "lines": ["Health score 90/100", "No alerts"]},
        junk=lambda: {"files": [1] * 40, "total_size": 3 * 1024**3}, commits=lambda: "VEDA: 4 commits")


def test_parse_time_and_names():
    assert parse_time("7:30") == "07:30" and parse_time("7 am") == "07:00" and parse_time("6.15 pm") == "18:15"
    assert parse_time("12 am") == "00:00" and parse_time("19:05") == "19:05" and parse_time("noon") is None
    assert parse_time("25:00") is None
    assert which_routine("turn off the nightly cleanup") == "nightly_cleanup"
    assert which_routine("morning briefing at 7") == "morning_briefing" and which_routine("weekly report") == "weekly_report"
    assert which_routine("something else") is None


def test_configure_off_on_time_and_day(routines):
    assert "off" in routines.configure("turn off the nightly cleanup")
    assert routines.conf("nightly_cleanup")["enabled"] is False
    assert routines.configure("set the morning briefing at 7:30") == "The morning briefing is on at 07:30."
    assert routines.conf("morning_briefing")["time"] == "07:30"
    assert routines.configure("weekly report on friday at 6 pm") == "The weekly report is on at 18:00 on fri."
    assert "Which routine" in routines.configure("turn on the thing")
    text = routines.status()
    assert "nightly cleanup check: off" in text and "morning briefing: on, 07:30" in text and "weekly report: on, 18:00 fri" in text


def test_due_once_per_day_with_catch_up_and_grace(routines, sent):
    day = datetime(2026, 12, 1, 7, 59)  # a Tuesday
    assert routines.tick(day) == []  # not yet
    assert routines.tick(day.replace(hour=8, minute=0)) == ["morning_briefing"]
    assert routines.tick(day.replace(hour=8, minute=1)) == []  # already ran today
    assert sent[0][0] == "notice" and sent[0][1].startswith("Good morning, sir. Health score 90/100. No alerts.")
    assert sent[0][2] == {"routine": "morning_briefing"}
    late = datetime(2026, 12, 2, 12, 0)  # laptop opened at noon: 4 h after 08:00, inside the 6 h grace
    assert "morning_briefing" in routines.tick(late)
    tooLate = datetime(2026, 12, 3, 15, 0)  # 7 h late: skipped, not run at an odd time
    assert "morning_briefing" not in routines.tick(tooLate)


def test_nightly_cleanup_only_suggests_and_skips_small(routines, sent):
    at = datetime(2026, 12, 1, 22, 30)
    assert "nightly_cleanup" in routines.tick(at)
    text = sent[-1][1]
    assert "3.0 GB" in text and "Say 'clean junk' for a dry run" in text and "without your approval" in text
    routines.junk_fn = lambda: {"files": [1], "total_size": 10 * 1024**2}
    db.set_setting(routines.db, "routine.nightly_cleanup.last", "2000-01-01")
    n = len(sent)
    assert "nightly_cleanup" in routines.tick(at + timedelta(days=1)) and len(sent) == n  # too small: no message


def test_weekly_report_runs_on_the_right_day_and_writes_a_file(routines, sent, cfg):
    now = datetime(2026, 12, 6, 18, 5)  # Sunday
    iso = (now - timedelta(days=2)).isoformat(timespec="seconds")
    with closing(db.connect(cfg["paths"]["db_file"])) as conn, conn:
        conn.execute("INSERT INTO expenses(ts, amount, category, note) VALUES(?, 450, 'food', 'x')", (iso,))
        conn.execute("INSERT INTO expenses(ts, amount, category, note) VALUES(?, 150, 'travel', 'y')", (iso,))
        conn.execute("INSERT INTO prep_log(ts, minutes) VALUES(?, 90)", (iso,))
        conn.execute("INSERT INTO todos(ts, text, done) VALUES(?, 'a', 1)", (iso,))
        conn.execute("INSERT INTO health_history(ts, cpu, ram, disk, temp, score) VALUES(?, 1, 1, 1, 1, 80)", (iso,))
    assert routines.tick(now - timedelta(days=1)) == []  # Saturday: not the day
    routines.clock = lambda: now
    assert "weekly_report" in routines.tick(now)
    text = sent[-1][1]
    assert text.startswith("Your weekly report is ready (Spending: Rs 600 in 2 entries; most on food (Rs 450)")
    path = Path(cfg["paths"]["reports_dir"]) / "weekly-2026-12-06.md"
    body = path.read_text(encoding="utf-8")
    assert "Study: 1.5 hours over 1 days" in body and "PC health: average score 80/100" in body
    assert "VEDA: 4 commits" in body and "To-dos: 1 done" in body


def test_briefing_news_is_optional_and_survives_offline(routines):
    assert "In the news" not in routines.briefing_text()
    routines._save_conf("morning_briefing", news=True)
    routines.news_fn = lambda: ["A", "B", "C", "D"]
    assert routines.briefing_text().endswith("In the news: A; B; C.")
    routines.news_fn = lambda: (_ for _ in ()).throw(OSError("offline"))
    assert "In the news" not in routines.briefing_text()


def test_master_switch_and_failures_do_not_stop_others(routines, sent):
    routines.master = False
    assert routines.tick(datetime(2026, 12, 1, 8, 0)) == []
    routines.master = True
    routines.briefing_fn = lambda: 1 / 0
    ran = routines.tick(datetime(2026, 12, 1, 22, 30))
    assert ran == ["nightly_cleanup"] or "nightly_cleanup" in ran  # the broken briefing did not block the cleanup


def test_background_loop_starts_and_stops(routines):
    routines.interval = 0.01
    routines._stop.wait = lambda t=None: routines._stop.is_set()  # no real waiting
    routines.start()
    routines.stop()
    assert routines._thread is not None


# ---- Windows security ---------------------------------------------------------------------------------


def _status(**kw):
    base = {"AntivirusEnabled": True, "RealTimeProtectionEnabled": True, "AMServiceEnabled": True,
            "AntivirusSignatureLastUpdated": "2026-11-29T10:00:00", "QuickScanEndTime": "2026-11-25T10:00:00",
            "FullScanEndTime": None}
    base.update(kw)
    return json.dumps(base)


def test_defender_status_variants():
    now = datetime(2026, 11, 30, 12, 0)
    text, data = winsec.defender_status(lambda s, timeout=0: _status(), now)
    assert text.endswith("All good.") and "last scan 25 Nov" in text and data["problems"] == []
    text, data = winsec.defender_status(lambda s, timeout=0: _status(RealTimeProtectionEnabled=False), now)
    assert "real-time protection is OFF" in text and "Open Windows Security" in text
    text, _ = winsec.defender_status(lambda s, timeout=0: _status(AntivirusSignatureLastUpdated="2026-11-20T00:00:00"), now)
    assert "10 days old" in text
    text, _ = winsec.defender_status(lambda s, timeout=0: _status(QuickScanEndTime=None), now)
    assert "no scan recorded" in text and "It's been a while" in text
    text, _ = winsec.defender_status(lambda s, timeout=0: _status(QuickScanEndTime="/Date(1764000000000)/"), now)
    assert "last scan" in text
    assert "couldn't read" in winsec.defender_status(lambda s, timeout=0: None)[0]
    assert "couldn't read" in winsec.defender_status(lambda s, timeout=0: "not json")[0]


def test_quick_scan_and_updates():
    assert winsec.quick_scan(lambda s, timeout=0: "0\n") == (True, "Defender quick scan finished. No threats recorded.")
    ok, text = winsec.quick_scan(lambda s, timeout=0: "2")
    assert ok and "2 threat detection" in text
    assert winsec.quick_scan(lambda s, timeout=0: None)[0] is False
    assert "up to date" in winsec.pending_updates(lambda s, timeout=0: "")[0]
    text, titles = winsec.pending_updates(lambda s, timeout=0: "KB1 Security\nKB2 Driver\nKB3\nKB4\n")
    assert text.startswith("4 Windows updates waiting: KB1 Security; KB2 Driver; KB3 and 1 more") and len(titles) == 4
    assert "couldn't check" in winsec.pending_updates(lambda s, timeout=0: None)[0]


def test_actions_scan_is_a_proposal_and_runs_in_background(cfg, safety):
    told = []
    reg = Registry(cfg, safety, junk_env={})
    reg.auto.run = lambda s, timeout=0: "0"
    reg.auto.notify = told.append
    text, _, prop = reg.auto.defender_scan()
    assert prop is not None and prop.status == "proposed" and "quick scan" in text
    out = safety.apply(prop.id)
    assert out.ok and "has started" in out.message
    for _ in range(100):
        if told:
            break
        import time
        time.sleep(0.02)
    assert told and "quick scan finished" in told[0]
    reg.auto.run = lambda s, timeout=0: "KB5 Update"
    assert "Checking Windows Update" in reg.auto.update_check()[0]
    for _ in range(100):
        if len(told) > 1:
            break
        time.sleep(0.02)
    assert "1 Windows update waiting" in told[1] and reg.auto.updates_text == told[1]


# ---- modes --------------------------------------------------------------------------------------------


class FakeProd:
    def __init__(self):
        self.calls = []

    def focus(self, action=None, minutes=None):
        self.calls.append((action, minutes))
        if action == "stop" and not any(c[0] == "start" for c in self.calls):
            raise RuntimeError("none")
        return "ok", None


def test_modes_find_describe_apply_off(cfg):
    opened, muted, prod = [], [], FakeProd()
    m = Modes(cfg, prod, muted.append, opener=opened.append, closer=lambda names: ["spotify"])
    assert m.names() == ["coding", "gaming", "job-search", "night", "study"]
    assert m.find("switch to job search mode") == "job-search" and m.find("night mode please") == "night"
    assert m.find("airplane mode") is None and norm("Job Search") == "job-search"
    assert "mute my microphone" in m.describe("night") and any("close onedrive" in d for d in m.describe("gaming"))
    assert m.apply("coding").startswith("Coding mode is on. (opened code)") and opened == ["code"]
    assert "25-minute focus" in m.apply("study") and prod.calls == [("start", 25)]
    assert "microphone muted" in m.apply("night") and muted == [True]
    assert "closed spotify" in m.apply("gaming")
    assert m.off() == "Gaming mode is off." and muted[-1] is False and prod.calls[-1] == ("stop", None)
    assert m.off() == "No mode was on."


def test_modes_survive_a_missing_app_and_focus_error(cfg):
    def boom(target):
        raise OSError("not found")

    m = Modes(cfg, FakeProd(), None, opener=boom, closer=lambda n: [])
    assert "could not open code" in m.apply("coding")
    m.apply("gaming")
    m.active = "study"
    assert m.off() == "Study mode is off."  # the failing focus stop is ignored


def test_close_matching_terminates_only_named_processes():
    class P:
        def __init__(self, name):
            self.info = {"name": name}
            self.ended = False

        def terminate(self):
            self.ended = True

    procs = [P("Spotify.exe"), P("notepad.exe"), P("TEAMS.EXE")]

    class Ps:
        NoSuchProcess = AccessDenied = RuntimeError

        @staticmethod
        def process_iter(attrs):
            return procs

    assert close_matching(["spotify", "teams.exe"], Ps) == ["spotify", "teams"]
    assert [p.ended for p in procs] == [True, False, True]


def test_mode_switch_asks_before_closing_apps_and_applies_after_yes(cfg, safety):
    reg = Registry(cfg, safety, junk_env={})
    opened, closed = [], []
    reg.auto.modes.opener, reg.auto.modes.closer = opened.append, lambda n: closed.extend(n) or ["teams"]
    text, data, prop = reg.auto.mode_switch("switch to gaming mode")
    assert prop is not None and "close onedrive, teams, spotify" in text and closed == []  # nothing happened yet
    out = safety.apply(prop.id)
    assert out.ok and "Gaming mode is on" in out.message and closed == ["onedrive", "teams", "spotify"]
    text, data, prop = reg.auto.mode_switch("coding mode")  # no apps to close: immediate
    assert prop is None and opened == ["code"] and data == {"mode": "coding"}
    assert "I don't know that mode" in reg.auto.mode_switch("airplane mode")[0]
    assert "Modes:" in reg.auto.modes_list()[0] and "Active now: coding" in reg.auto.modes_list()[0]
    assert reg.auto.mode_off()[0] == "Coding mode is off."
    cfg["modes"] = {}
    assert "No modes are set up" in Registry(cfg, safety, junk_env={}).auto.modes_list()[0]


# ---- plugins ------------------------------------------------------------------------------------------

GOOD = '''
def roll(sides: int = 6):
    return f"rolled {sides}", {"sides": sides}

TOOLS = [{"name": "roll_dice", "description": "Roll a dice.", "func": roll,
          "params": {"sides": (int, 6, "sides")}, "triggers": [r"\\broll (a )?dice\\b"]},
         {"name": "echo_text", "description": "Echo.", "func": lambda text: "echo: " + text,
          "params": {"text": (str, ..., "what to echo")}, "triggers": [r"^echo\\b"]}]
'''


def test_plugin_loading_and_problems(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "dice.py").write_text(GOOD)
    (folder / "_skip.py").write_text(GOOD)
    (folder / "broken.py").write_text("def x(:\n")
    (folder / "badname.py").write_text('TOOLS=[{"name":"Bad Name","func":lambda: 1}]')
    (folder / "nofunc.py").write_text('TOOLS=[{"name":"no_func_tool"}]')
    (folder / "dupe.py").write_text('TOOLS=[{"name":"disk_usage","func":lambda: 1}]')
    (folder / "badre.py").write_text('TOOLS=[{"name":"bad_regex","func":lambda: 1,"triggers":["("]}]')
    tools, problems = load_plugins(folder, {"disk_usage"})
    assert [t.name for t in tools] == ["roll_dice", "echo_text"]
    joined = " | ".join(problems)
    assert "broken.py: SyntaxError" in joined and "badname.py" in joined and "nofunc.py" in joined
    assert "already exists" in joined and "badre.py" in joined and "_skip" not in joined
    assert load_plugins(None, set()) == ([], []) and load_plugins(tmp_path / "none", set()) == ([], [])


def test_plugin_tools_are_registered_triggered_and_listed(cfg, safety, tmp_path):
    folder = Path(cfg["plugins"]["dir"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "dice.py").write_text(GOOD)
    (folder / "clash.py").write_text('TOOLS=[{"name":"disk_usage","func":lambda: 1}]')
    reg = Registry(cfg, safety, junk_env={})
    assert {"roll_dice", "echo_text"} <= set(reg.tools) and reg.tools["disk_usage"].func.__name__ != "<lambda>"
    assert reg.call("roll_dice", {"sides": 20}).text == "rolled 20"
    assert reg.call("roll_dice", {"sides": 20}).data == {"sides": 20}
    assert reg.call("echo_text", {"text": "hi"}).text == "echo: hi"
    assert reg.plugin_intent("please roll a dice now") == ("roll_dice", {})
    assert reg.plugin_intent("echo hello there") == ("echo_text", {"text": "echo hello there"})
    assert reg.plugin_intent("what is the weather") is None

    class NoLlm:
        def run(self, text, history=None):
            return "llm"

    a = Assistant(cfg, safety, reg, llm=NoLlm())
    assert a.handle("roll a dice", Session()).text == "rolled 6"  # trigger: no language model needed
    listing = a.handle("list plugins", Session()).text
    assert "roll_dice (dice.py)" in listing and "skipped - clash.py: a built-in tool is called 'disk_usage'" in listing
    cfg["plugins"]["enabled"] = False
    assert "roll_dice" not in Registry(cfg, safety, junk_env={}).tools


def test_empty_plugin_folder_message(cfg, safety):
    assert "No plugins installed" in Registry(cfg, safety, junk_env={}).auto.plugins_list()[0]


# ---- macros -------------------------------------------------------------------------------------------


def test_macro_names():
    assert macro_name("teach you a routine called morning setup") == "morning setup"
    assert macro_name("start recording a macro named focus time") == "focus time"
    assert macro_name("teach it a routine") == ""
    assert run_name("run the morning setup routine") == "morning setup"
    assert run_name("please play my night wind down macro") == "night wind down"
    assert run_name("delete the macro focus time") == "focus time"


def test_macro_store(cfg):
    Path(cfg["paths"]["db_file"]).parent.mkdir(parents=True, exist_ok=True)
    db.init_db(cfg["paths"]["db_file"])
    m = Macros(cfg)
    assert "What should I call it" in m.start("")
    assert m.stop() == "I wasn't recording anything."
    assert m.start("morning setup").startswith("Recording 'morning setup'")
    m.add("system health")
    m.add("   ")
    assert m.stop(keep=False) == "Dropped the recording 'morning setup'." and m.names() == []
    m.start("x")
    assert "had no steps" in m.stop()
    m.start("morning setup")
    for s in ["system health", "list my todos"]:
        m.add(s)
    assert m.stop() == "Saved the routine 'morning setup' with 2 steps. Say 'run morning setup'."
    assert m.get("morning") == ["system health", "list my todos"] and m.get("nothing") is None
    assert "morning setup: system health -> list my todos" in m.listing()
    assert m.delete("nope").startswith("I don't have") and m.delete("morning setup").startswith("Deleted")
    assert "No taught routines" in m.listing()
    m.start("big")
    for i in range(30):
        m.add(f"step {i}")
    assert len(m.steps) == 20


def test_teach_and_replay_through_the_assistant(cfg, safety):
    class NoLlm:
        def run(self, text, history=None):
            return "llm"

    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    s = Session()
    assert a.handle("teach you a routine called quick check", s).text.startswith("Recording 'quick check'")
    a.handle("list my todos", s)  # carried out now and remembered
    a.handle("yes", s)  # approvals are never recorded
    a.handle("snooze for 5 minutes", s)
    assert a.handle("stop recording", s).text == "Saved the routine 'quick check' with 2 steps. Say 'run quick check'."
    out = a.handle("run the quick check routine", s).text
    assert out.startswith("Ran 'quick check':") and "1. list my todos ->" in out and "2. snooze for 5 minutes ->" in out
    assert "quick check" in a.handle("list my macros", s).text
    assert "I don't have a routine called 'nope'" in a.handle("run the nope routine", s).text
    assert a.handle("delete the macro quick check", s).text == "Deleted the routine 'quick check'."


def test_replay_stops_at_a_safety_approval(cfg, safety, tmp_path):
    class NoLlm:
        def run(self, text, history=None):
            return "llm"

    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    s = Session()
    a.handle("teach you a routine called tidy", s)
    a.handle("switch to gaming mode", s)  # proposes (closing apps needs a yes)
    a.handle("no", s)
    a.handle("list my todos", s)
    a.handle("stop recording", s)
    a.registry.auto.modes.closer = lambda n: []
    out = a.handle("run the tidy routine", s).text
    assert "Stopped at step 1: it needs your approval" in out and "list my todos" not in out.split("Stopped")[0]
    assert s.pending is not None


# ---- Telegram -----------------------------------------------------------------------------------------


class FakeHttp:
    def __init__(self, updates=None):
        self.calls, self.updates = [], updates or []

    def __call__(self, method, params):
        self.calls.append((method, params))
        if method == "getUpdates":
            return {"result": self.updates}
        return {"ok": True}

    def sent(self):
        return [p["text"] for m, p in self.calls if m == "sendMessage"]


def bot_with(cfg, http, handle=lambda t: "reply: " + t, **opts):
    cfg["telegram"].update(enabled=True, token="123:ABC", chat_id=42, **opts)
    return TelegramBot(cfg, handle, http)


def msg(text, chat=42, uid=1):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": chat}}}


def test_bot_answers_only_the_owner(cfg):
    http = FakeHttp()
    bot = bot_with(cfg, http)
    bot.process(msg("system health"))
    bot.process(msg("system health", chat=99))
    bot.process({"update_id": 3, "message": {"chat": {"id": 42}}})  # no text (a photo)
    assert http.sent() == ["reply: system health"] and http.calls[0][1]["chat_id"] == 42


def test_bot_onboarding_tells_the_chat_id_once_and_runs_nothing(cfg):
    http, ran = FakeHttp(), []
    cfg["telegram"].update(enabled=True, token="t", chat_id=0)
    bot = TelegramBot(cfg, lambda t: ran.append(t) or "x", http)
    bot.process(msg("delete everything", chat=777))
    bot.process(msg("hello", chat=777))
    assert ran == [] and len(http.sent()) == 1 and "Your chat id is 777" in http.sent()[0]


def test_bot_refuses_approvals_unless_allowed(cfg):
    http, ran = FakeHttp(), []
    bot = bot_with(cfg, http, handle=lambda t: ran.append(t) or "done")
    for t in ("yes", "undo that", "confirm again"):
        bot.process(msg(t))
    assert ran == [] and all("only work at the PC" in s for s in http.sent()) and len(http.sent()) == 3
    http2 = FakeHttp()
    bot2 = bot_with(cfg, http2, allow_actions=True)
    bot2.process(msg("yes"))
    assert http2.sent() == ["reply: yes"]


def test_bot_errors_chunks_and_send_failures(cfg):
    http = FakeHttp()
    bot = bot_with(cfg, http, handle=lambda t: 1 / 0)
    bot.process(msg("x"))
    assert http.sent() == ["Something went wrong on my side."]
    http.calls.clear()
    bot.send("a" * 8000)
    assert [len(s) for s in http.sent()] == [3500, 3500, 1000]

    def down(method, params):
        raise OSError("offline")

    bot._http = down
    bot.send("hello")  # no crash
    bot.send("")
    bot.chat_id = 0
    bot.send("no target")


def test_bot_poll_offset_notify_and_status(cfg):
    http = FakeHttp([msg("a", uid=10), msg("b", uid=11)])
    bot = bot_with(cfg, http)
    assert bot.poll_once() == 2 and bot.offset == 12 and http.calls[0][1]["offset"] == 0
    bot.notify("Reminder: stand up")
    assert http.sent()[-1] == "Reminder: stand up"
    cfg["telegram"]["forward_notices"] = False
    n = len(http.calls)
    bot.notify("quiet")
    assert len(http.calls) == n
    assert "approvals (yes / undo) must be done at the PC" in bot.status()
    cfg["telegram"]["allow_actions"] = True
    assert "approvals from the phone are allowed" in bot.status()
    off = TelegramBot({**cfg, "telegram": {"enabled": False}}, lambda t: t, http)
    assert "bot is off" in off.status() and not off.enabled and off.start() is False
    no_token = TelegramBot({**cfg, "telegram": {"enabled": True, "token": "", "chat_id": 1}}, lambda t: t, http)
    assert "no token" in no_token.status()
    no_chat = TelegramBot({**cfg, "telegram": {"enabled": True, "token": "t", "chat_id": 0}}, lambda t: t, http)
    assert "tell you your chat id" in no_chat.status()


def test_bot_thread_loop_survives_errors(cfg):
    calls = []

    def flaky(method, params):
        calls.append(method)
        if len(calls) == 1:
            raise OSError("offline")
        bot.stop()
        return {"result": []}

    bot = bot_with(cfg, flaky)
    bot._stop.wait = lambda t=None: False  # skip the 10 s back-off
    assert bot.start() is True
    bot._thread.join(3)
    assert calls[:2] == ["getUpdates", "getUpdates"] and bot.start() in (True, False)


def test_telegram_token_comes_from_the_environment(cfg, monkeypatch):
    monkeypatch.setenv("VEDA_TELEGRAM_TOKEN", "9:ZZ")
    cfg["telegram"].update(enabled=True, token="")
    assert TelegramBot(cfg, lambda t: t, FakeHttp()).token == "9:ZZ"


# ---- server wiring, notifier, router -----------------------------------------------------------------


def test_notifier_forwards_to_the_phone(cfg):
    hub, got = Hub(), []

    class Prod:
        last_reminder_id = None

    n = Notifier(hub, cfg, Prod())
    n.forward = got.append
    n("notice", "Report ready", {})
    assert got == ["Report ready"]
    n.forward = lambda t: 1 / 0
    n("notice", "still shown", {})  # a broken forwarder never blocks the HUD
    assert hub.since(0)[1][-1]["text"] == "still shown"


def test_server_wires_routines_modes_and_telegram(cfg, safety):
    from veda.main import build_server

    class NoLlm:
        def run(self, text, history=None):
            return "ok"

    cfg["voice"]["speak"] = False
    cfg["telegram"].update(enabled=True, token="1:A", chat_id=5)
    app, _ = build_server(cfg, voice=False, assistant=Assistant(cfg, safety, Registry(cfg, safety, junk_env={}),
                                                                llm=NoLlm()))
    reg = app.state.routines
    assert reg.deliver is not None and app.state.hub.muted is False
    app.state.hub.set_muted(True)  # what night mode does through Modes.set_muted
    assert app.state.hub.muted is True
    app.state.hub.set_muted(False)
    assert reg.briefing_text().startswith("Good")
    assert app.state.telegram is not None and app.state.telegram.chat_id == 5
    sent = []
    app.state.telegram._http = lambda m, p: sent.append((m, p)) or {"ok": True}
    reg.deliver("notice", "Report ready", {})
    assert sent and sent[-1][1]["text"] == "Report ready"


@pytest.mark.parametrize("text,intent", [
    ("give me the briefing", "routine_briefing"), ("brief me", "routine_briefing"),
    ("what's my day look like", "routine_briefing"), ("weekly report", "routine_weekly"),
    ("turn off the nightly cleanup", "routine_set"), ("set the morning briefing at 7 am", "routine_set"),
    ("scheduled routines", "routines_status"), ("is defender on", "defender_status"),
    ("am i protected", "defender_status"), ("run a defender scan", "defender_scan"),
    ("scan for viruses", "defender_scan"), ("check for windows updates", "update_check"),
    ("any updates pending", "update_check"), ("switch to coding mode", "mode_switch"),
    ("night mode", "mode_switch"), ("exit night mode", "mode_off"), ("normal mode", "mode_off"),
    ("list modes", "modes_list"), ("focus mode", "focus_timer"), ("teach it a routine called x", "macro_record"),
    ("stop recording", "macro_stop"), ("that's it", "macro_stop"), ("run morning setup routine", "macro_run"),
    ("list my macros", "macro_list"), ("delete the macro x", "macro_delete"), ("list plugins", "plugins_list"),
    ("telegram status", "telegram_status"), ("stop", "cancel"), ("research status", "research_status"),
])
def test_router_rules_for_phase_8(text, intent):
    got = route(text)
    assert got and got.name == intent, (text, got)


def test_registry_has_the_tools_and_hides_them_from_the_llm(cfg, safety):
    reg = Registry(cfg, safety, junk_env={})
    for name in ("routine_briefing", "routine_weekly", "routines_status", "routine_set", "defender_status",
                 "defender_scan", "update_check", "modes_list", "mode_switch", "mode_off", "plugins_list"):
        assert name in reg.tools and reg.tools[name].llm is False
    assert reg.call("routines_status").text.startswith("Routines:")
    assert reg.call("routine_briefing").text.endswith(".")


def test_dotenv_keeps_secrets_out_of_veda_yaml(tmp_path, monkeypatch):
    from veda.config import load_config, load_dotenv

    (tmp_path / ".env").write_text('# secrets\nVEDA_TELEGRAM_TOKEN="12:abc"\nexport BRAVE_API_KEY = key1\nEMPTY=\n'
                                   'bad line\nALREADY=file\n', encoding="utf-8")
    for k in ("VEDA_TELEGRAM_TOKEN", "BRAVE_API_KEY", "EMPTY"):
        monkeypatch.setenv(k, "x")  # registers the clean-up, so nothing leaks into other tests
        monkeypatch.delenv(k)
    monkeypatch.setenv("ALREADY", "real")  # a real environment variable wins
    assert sorted(load_dotenv(tmp_path)) == ["BRAVE_API_KEY", "VEDA_TELEGRAM_TOKEN"]
    import os
    assert os.environ["VEDA_TELEGRAM_TOKEN"] == "12:abc" and os.environ["BRAVE_API_KEY"] == "key1"
    assert os.environ["ALREADY"] == "real" and "EMPTY" not in os.environ
    assert load_dotenv(tmp_path / "nowhere") == []
    cfg = load_config(None)  # cwd is tmp_path here
    assert TelegramBot(cfg, lambda t: t, FakeHttp()).token == "12:abc"
