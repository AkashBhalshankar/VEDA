"""Phase 6, part 1: reminders, notes, to-dos and the focus timer."""
# covers: F1, F2, F3, F4, P1

from contextlib import closing
from datetime import datetime, timedelta

import pytest

from veda import db
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.api.hub import Hub, Notifier
from veda.productivity.actions import Productivity
from veda.productivity.pomodoro import Pomodoro
from veda.productivity.scheduler import Scheduler
from veda.productivity.store import Notes, Reminders, Todos
from veda.productivity.timeparse import describe, next_repeat, parse_when

NOW = datetime(2026, 11, 30, 10, 0)  # a Monday, 10:00


class Clock:
    def __init__(self, start=NOW):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


# ---- F1: understanding times ---------------------------------------------------------------------


@pytest.mark.parametrize("text,at,repeat,rest", [
    ("call the bank in 10 minutes", NOW + timedelta(minutes=10), None, "call the bank"),
    ("in half an hour take a break", NOW + timedelta(minutes=30), None, "take a break"),
    ("in two hours water the plants", NOW + timedelta(hours=2), None, "water the plants"),
    ("in 3 days renew the pass", NOW + timedelta(days=3), None, "renew the pass"),
    ("in 30 seconds test", NOW + timedelta(seconds=30), None, "test"),
    ("at 5 pm call mom", datetime(2026, 11, 30, 17), None, "call mom"),
    ("call mom at 5", datetime(2026, 11, 30, 17), None, "call mom"),
    ("at 17:30 leave", datetime(2026, 11, 30, 17, 30), None, "leave"),
    ("at 6 am gym", datetime(2026, 12, 1, 6), None, "gym"),  # already past today: tomorrow
    ("at 9 call", datetime(2026, 11, 30, 21), None, "call"),  # the next 9 is tonight
    ("at noon lunch", datetime(2026, 11, 30, 12), None, "lunch"),
    ("at 12 lunch", datetime(2026, 11, 30, 12), None, "lunch"),
    ("tomorrow at 9 submit report", datetime(2026, 12, 1, 9), None, "submit report"),
    ("tomorrow at 5 demo", datetime(2026, 12, 1, 17), None, "demo"),
    ("at 7 yoga tomorrow", datetime(2026, 12, 1, 7), None, "yoga"),
    ("tomorrow submit report", datetime(2026, 12, 1, 9), None, "submit report"),
    ("on friday at 8 pm dinner", datetime(2026, 12, 4, 20), None, "dinner"),
    ("friday at 3 demo", datetime(2026, 12, 4, 15), None, "demo"),
    ("next monday standup", datetime(2026, 12, 7, 9), None, "standup"),
    ("monday at 9 standup", datetime(2026, 12, 7, 9), None, "standup"),  # Monday 9 already passed
    ("on 5th december pay rent", datetime(2026, 12, 5, 9), None, "pay rent"),
    ("december 12 meeting", datetime(2026, 12, 12, 9), None, "meeting"),
    ("on 3 march file taxes", datetime(2027, 3, 3, 9), None, "file taxes"),  # that date passed this year
    ("tonight call dad", datetime(2026, 11, 30, 21), None, "call dad"),
    ("in the evening go for a walk", datetime(2026, 11, 30, 18), None, "go for a walk"),
    ("every day at 7 am take medicine", datetime(2026, 12, 1, 7), "daily", "take medicine"),
    ("remind me daily at 8 to stretch", datetime(2026, 12, 1, 8), "daily", "remind me to stretch"),
    ("every monday at 9 team meeting", datetime(2026, 12, 7, 9), "weekly", "team meeting"),
    ("every weekday at 8 am standup", datetime(2026, 12, 1, 8), "weekdays", "standup"),
    ("every month at 9 am pay rent", datetime(2026, 12, 1, 9), "monthly", "pay rent"),
])
def test_parse_when(text, at, repeat, rest):
    when = parse_when(text, NOW)
    assert when.repeat == repeat and when.rest == rest
    if at is not None:
        assert when.at == at


def test_text_without_a_time_has_no_time():
    when = parse_when("buy milk", NOW)
    assert when.at is None and when.rest == "buy milk"
    assert parse_when("the 12 inch pizza", NOW).at is None
    assert parse_when("disk is at 80 percent", NOW).at is None  # a percentage is not a clock time
    assert parse_when("a few things", NOW).at is None


def test_notes_about_assumed_defaults_and_bad_dates():
    assert parse_when("friday", NOW).note == "assumed 9 AM"
    assert parse_when("on 31 february party", NOW).at is None  # not a real date


def test_next_repeat_and_describe():
    mon = datetime(2026, 12, 4, 9)  # Friday
    assert next_repeat(mon, "daily") == datetime(2026, 12, 5, 9)
    assert next_repeat(mon, "weekdays") == datetime(2026, 12, 7, 9)  # skips the weekend
    assert next_repeat(mon, "weekly") == datetime(2026, 12, 11, 9)
    assert next_repeat(datetime(2026, 12, 31, 8), "monthly") == datetime(2027, 1, 31, 8)
    assert next_repeat(datetime(2026, 1, 31, 8), "monthly") == datetime(2026, 2, 28, 8)
    assert next_repeat(mon, "whatever") == datetime(2026, 12, 5, 9)
    assert describe(NOW + timedelta(hours=7), NOW) == "today at 5:00 PM"
    assert describe(datetime(2026, 12, 1, 9, 30), NOW) == "tomorrow at 9:30 AM"
    assert describe(datetime(2026, 12, 4, 20), NOW) == "Friday at 8:00 PM"
    assert describe(datetime(2026, 12, 25, 8), NOW) == "Fri 25 Dec at 8:00 AM"


# ---- F2: stores -----------------------------------------------------------------------------------


@pytest.fixture
def path(tmp_path):
    return tmp_path / "veda.db"


def test_schema_upgrades_from_version_1(path):
    from veda.db.schema import MIGRATIONS

    with closing(db.connect(path)) as conn:  # an existing Phase 0-5 database
        conn.executescript(MIGRATIONS[1])
        conn.execute("PRAGMA user_version = 1")
        conn.execute("INSERT INTO reminders(ts, text, remind_at) VALUES('t', 'old', '2026-01-01 00:00:00')")
        conn.commit()
    assert db.init_db(path) == db.SCHEMA_VERSION
    with closing(db.connect(path)) as conn:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(reminders)")]
        assert "repeat" in cols and conn.execute("SELECT text FROM reminders").fetchone()[0] == "old"
        conn.execute("SELECT * FROM focus_sessions").fetchall()


def test_reminders_due_close_one_off_and_move_repeating(path):
    clock = Clock()
    r = Reminders(path, clock)
    one = r.add("call the bank", NOW + timedelta(minutes=5))
    daily = r.add("stretch", NOW + timedelta(minutes=5), "daily")
    later = r.add("later", NOW + timedelta(days=2))
    assert r.due() == []
    clock.advance(minutes=6)
    fired = r.due()
    assert [f["text"] for f in fired] == ["call the bank", "stretch"] and not fired[0]["late"]
    assert r.due() == []  # delivered once
    assert r.get(one)["done"] == 1 and r.get(daily)["done"] == 0
    assert r.get(daily)["at"] == NOW + timedelta(days=1, minutes=5) and r.get(later)["done"] == 0


def test_missed_repeating_reminders_do_not_pile_up(path):
    clock = Clock()
    r = Reminders(path, clock)
    rid = r.add("water", NOW + timedelta(minutes=1), "daily")
    clock.advance(days=5)  # VEDA was off for five days
    fired = r.due()
    assert len(fired) == 1 and fired[0]["late"]
    assert r.get(rid)["at"] > clock()
    assert r.due() == []


def test_cancel_snooze_and_cancel_by_words(path):
    clock = Clock()
    r = Reminders(path, clock)
    a = r.add("call the bank", NOW + timedelta(hours=1))
    r.add("buy milk", NOW + timedelta(hours=2))
    assert [x["text"] for x in r.cancel_matching("bank")] == ["call the bank"] and not r.cancel(a)
    assert [x["text"] for x in r.upcoming()] == ["buy milk"]
    assert r.cancel_matching("zzz") == [] and r.cancel_matching("") == []
    clock.advance(hours=3)
    fired = r.due()
    at = r.snooze(fired[0]["id"], 15)
    assert at == clock() + timedelta(minutes=15) and r.get(fired[0]["id"])["done"] == 0
    assert r.snooze(999) is None


def test_notes_search_and_tags(path):
    n = Notes(path, Clock())
    a = n.add("The wifi password is on the router #home")
    n.add("Ideas for the startup pitch")
    assert [x["id"] for x in n.find("wifi router")] == [a]
    assert n.find("home")[0]["id"] == a  # tags are searchable
    assert len(n.find()) == 2 and n.find("zzz") == [] and n.count() == 2
    assert n.find()[0]["text"].startswith("Ideas")  # newest first
    assert n.delete(a) and not n.delete(a)


def test_todos_open_complete_match_delete(path):
    t = Todos(path, Clock())
    a = t.add("buy milk")
    b = t.add("finish the report", NOW + timedelta(days=1))
    t.add("call mom")
    assert [x["text"] for x in t.open()] == ["finish the report", "buy milk", "call mom"]  # due ones first
    assert [x["id"] for x in t.match("the report")] == [b] and t.match("zz") == [] and t.match("") == []
    assert t.complete(a)["text"] == "buy milk" and t.complete(a) is None
    assert t.done_today() == 1 and len(t.open()) == 2
    assert t.delete(b) and not t.delete(b)
    assert t.clear_done() == 1


# ---- focus timer ----------------------------------------------------------------------------------


def test_pomodoro_cycles_between_work_and_break(path):
    now = [0.0]
    p = Pomodoro(path, clock=lambda: now[0], wall=lambda: NOW)
    assert "No focus session" in p.status() and p.tick() is None and p.stop().startswith("No focus")
    assert "25 minutes" in p.start(25, 5, 2)
    assert p.phase == "work" and p.remaining() == 1500 and "25:00 left (block 1 of 2)" in p.status()
    now[0] = 1499
    assert p.tick() is None
    now[0] = 1500
    assert "5 minute break" in p.tick() and p.phase == "break"
    assert p.minutes_today() == 25
    now[0] = 1800
    assert "Back to focus" in p.tick() and p.phase == "work" and "block 2 of 2" in p.status()
    now[0] = 3300
    assert "All 2 focus blocks" in p.tick() and p.phase == "idle" and p.minutes_today() == 50


def test_pomodoro_stop_logs_an_unfinished_block(path):
    now = [0.0]
    p = Pomodoro(path, clock=lambda: now[0], wall=lambda: NOW)
    p.start(10, 2, 3)
    assert "stopped after 0 completed" in p.stop() and p.phase == "idle" and p.minutes_today() == 0
    assert Pomodoro().minutes_today() == 0  # without a database nothing is logged
    Pomodoro().start(1, 1, 1)


# ---- scheduler and notifier -----------------------------------------------------------------------


def test_scheduler_delivers_reminders_and_focus_messages(path):
    clock, now = Clock(), [0.0]
    r = Reminders(path, clock)
    r.add("call the bank", NOW + timedelta(minutes=1))
    pomo = Pomodoro(path, clock=lambda: now[0])
    pomo.start(1, 1, 1)
    got = []
    s = Scheduler(r, pomo, lambda kind, text, data: got.append((kind, text, data.get("id"))))
    assert s.tick() == 0
    clock.advance(minutes=2)
    now[0] = 61
    assert s.tick() == 2
    assert got[0][:2] == ("reminder", "call the bank") and got[1][0] == "focus"
    assert s.tick() == 0


def test_scheduler_survives_a_failing_delivery_and_runs_in_a_thread(path):
    clock = Clock()
    r = Reminders(path, clock)
    r.add("a", NOW)
    s = Scheduler(r, Pomodoro(), lambda *a: (_ for _ in ()).throw(RuntimeError("no audio")), interval=0.01)
    assert s.tick() == 0  # the error is logged, not raised
    got = []
    s2 = Scheduler(r, Pomodoro(), lambda kind, text, data: got.append(text), interval=0.01)
    r.add("b", NOW)
    s2.start()
    s2.start()  # a second start is a no-op
    import time as _t
    for _ in range(100):
        if got:
            break
        _t.sleep(0.02)
    s2.stop()
    assert got == ["b"]


def test_notifier_publishes_remembers_and_speaks_in_character(cfg, path):
    hub, said = Hub(), []

    class Prod:
        last_reminder_id = None

    prod = Prod()
    n = Notifier(hub, cfg, prod, speak=said.append)
    n("reminder", "call the bank", {"id": 7})
    n("focus", "Break over.", {})
    events = hub.since(0)[1]
    assert events[0] == {"type": "reminder", "text": "call the bank", "id": 7} and events[1]["type"] == "focus"
    assert prod.last_reminder_id == 7
    assert said == ["Excuse me, sir. A reminder: call the bank", "Break over."]
    cfg["voice"]["speak"] = False
    n("reminder", "silent", {"id": 8})
    assert len(said) == 2
    cfg["voice"]["speak"] = True
    Notifier(hub, cfg, prod, speak=lambda t: 1 / 0)("reminder", "x", {"id": 9})  # a broken speaker is survivable
    Notifier(hub, cfg, prod)("reminder", "no speaker", {"id": 10})


# ---- F3/F4: the words, the tools, the router ------------------------------------------------------


@pytest.fixture
def prod(cfg):
    return Productivity(cfg, Clock())


def test_set_reminder_replies_and_validates(prod):
    text, data = prod.set_reminder("remind me to call the bank at 5 pm")
    assert text == "Okay, I'll remind you: call the bank - today at 5:00 PM. (#1)" and data == {"id": 1}
    assert "repeating every day" in prod.set_reminder("remind me every day at 7 am to take medicine")[0]
    assert "assumed 9 AM" in prod.set_reminder("remind me tomorrow to submit the form")[0]
    assert "When should I remind you" in prod.set_reminder("remind me to breathe")[0]
    assert "already passed" in prod.set_reminder("remind me today at 9 am to be early")[0]
    assert "Your timer is done" in prod.set_reminder("set a timer for 10 minutes")[0]
    timers = [r for r in prod.reminders.upcoming() if r["text"] == "Your timer is done"]
    assert timers and timers[0]["at"] == NOW + timedelta(minutes=10)


def test_reminder_list_cancel_and_snooze_words(prod):
    assert prod.list_reminders()[0] == "You have no reminders set."
    prod.set_reminder("remind me at 5 pm to call the bank")
    prod.set_reminder("remind me every monday at 9 am to plan the week")
    listing = prod.list_reminders()[0]
    assert "2 reminders:" in listing and "#1  today at 5:00 PM  call the bank" in listing and "every week" in listing
    assert prod.cancel_reminder("1")[0] == "Cancelled reminder #1: call the bank."
    assert "couldn't find" in prod.cancel_reminder("1")[0]
    assert prod.cancel_reminder("plan the week")[0] == "Cancelled: plan the week."
    assert "Which reminder" in prod.cancel_reminder("")[0] and "Which reminder" in prod.cancel_reminder("zzz")[0]
    assert prod.snooze()[0] == "There is no reminder to snooze."
    prod.last_reminder_id = 1
    assert prod.snooze(15)[0] == "Snoozed for 15 minutes."
    prod.last_reminder_id = 999
    assert prod.snooze()[0] == "There is no reminder to snooze."


def test_note_words(prod):
    assert prod.add_note("take a note: the wifi password is on the router")[0] == \
        "Noted: the wifi password is on the router (#1)"
    assert prod.add_note("remember that I parked on level 2")[0] == "Noted: I parked on level 2 (#2)"
    assert "What should I note" in prod.add_note("take a note")[0]
    text, rows = prod.find_notes("wifi")
    assert text.splitlines()[0] == "1 note about 'wifi':" and len(rows) == 1
    assert prod.find_notes()[0].startswith("2 notes:") and "No notes about 'zzz'" in prod.find_notes("zzz")[0]
    assert prod.delete_note(1)[0] == "Deleted note #1." and "couldn't find" in prod.delete_note(1)[0]


def test_todo_words(prod):
    assert prod.list_todos()[0] == "Your to-do list is empty."
    text, data = prod.add_todo("add buy milk to my to-do list")
    assert text == "Added to your to-do list: buy milk. 1 open. (#1)"
    assert "due tomorrow at 9:00 AM" in prod.add_todo("add a task finish the report by tomorrow")[0]
    assert "What should I add" in prod.add_todo("add a task")[0]
    listing = prod.list_todos()[0]
    assert "2 open" in listing and "finish the report" in listing and "(due tomorrow" in listing
    assert prod.finish_todo("buy milk")[0] == "Done: buy milk. 1 left."
    assert "don't see" in prod.finish_todo("buy milk")[0]
    prod.add_todo("call mom")
    prod.add_todo("call dad")
    assert "matches" in prod.finish_todo("call")[0]  # two matches: ask which
    assert prod.finish_todo("2")[0].startswith("Done: finish the report")
    assert prod.delete_todo("call mom")[0] == "Removed: call mom."
    assert prod.delete_todo("4")[0] == "Removed to-do #4."
    assert "Which to-do" in prod.delete_todo("call")[0]  # nothing matches any more


def test_focus_words(prod):
    assert "No focus session" in prod.focus("status")[0]
    assert "30 minutes" in prod.focus("start", 30)[0]
    assert "already running" in prod.focus()[0]
    assert "Focused today: 0 min" in prod.focus("status")[0]
    assert "stopped" in prod.focus("stop")[0]


def test_briefing_summary_counts(prod):
    prod.set_reminder("remind me at 5 pm to call the bank")
    prod.set_reminder("remind me tomorrow to submit")
    prod.add_todo("buy milk")
    prod.add_note("a note")
    assert prod.summary() == {"reminders_today": 1, "todos_open": 1, "notes": 1, "prep": []}


@pytest.mark.parametrize("text,name,args", [
    ("remind me to call the bank at 5 pm", "set_reminder", {"text": "remind me to call the bank at 5 pm"}),
    ("set a timer for 10 minutes", "set_reminder", None), ("wake me up at 7 am", "set_reminder", None),
    ("set an alarm for 6 am", "set_reminder", None), ("remind me every day at 8 to stretch", "set_reminder", None),
    ("what are my reminders", "list_reminders", {}), ("show my reminders", "list_reminders", {}),
    ("cancel reminder 3", "cancel_reminder", {"target": "3"}),
    ("cancel the reminder about the bank", "cancel_reminder", {"target": "bank"}),
    ("snooze for 15 minutes", "snooze_reminder", {"minutes": 15}), ("snooze", "snooze_reminder", {}),
    ("take a note: wifi is on the router", "add_note", None), ("remember that I parked on level 2", "add_note", None),
    ("note that the meeting moved", "add_note", None),
    ("show my notes", "find_notes", {}), ("show notes about wifi", "find_notes", {"query": "wifi"}),
    ("delete note 4", "delete_note", {"id": 4}),
    ("add buy milk to my to-do list", "add_todo", None), ("add a task finish the report", "add_todo", None),
    ("to-do: call mom", "add_todo", None), ("put call mom on my todo list", "add_todo", None),
    ("what's on my to-do list", "list_todos", {}), ("show my to do list", "list_todos", {}),
    ("mark buy milk as done", "finish_todo", {"target": "buy milk"}),
    ("I finished the report", "finish_todo", {"target": "report"}),
    ("remove task 3", "delete_todo", {"target": "3"}),
    ("start a pomodoro", "focus_timer", {}), ("start a 50 minute focus session", "focus_timer", {"minutes": 50}),
    ("stop the pomodoro", "focus_timer", {"action": "stop"}),
    ("how much time is left on the pomodoro", "focus_timer", {"action": "status"}),
])
def test_router_productivity_phrases(text, name, args):
    intent = route(text)
    assert intent and intent.name == name
    if args is not None:
        assert intent.args == args


@pytest.mark.parametrize("text,name", [
    ("stop", "cancel"), ("cancel", "cancel"), ("yes", "confirm"), ("find the invoice from March", "search_files"),
    ("clean junk", "clean_junk"), ("what's eating my disk", "disk_usage"), ("kill notepad", "kill_process"),
    ("system health", "system_health"), ("hello", "smalltalk"), ("undo that", "undo")])
def test_existing_commands_are_not_hijacked(text, name):
    assert route(text).name == name


def test_assistant_end_to_end_without_the_llm(cfg, safety):
    class NoLlm:
        def run(self, text, history=None):
            raise AssertionError("the LLM must not be needed")

    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, Clock()))
    a, s = Assistant(cfg, safety, reg, llm=NoLlm()), Session()
    assert "I'll remind you: call the bank" in a.handle("remind me at 5 pm to call the bank", s).text
    assert a.handle("add buy milk to my to-do list", s).text.startswith("Added to your to-do list: buy milk")
    assert "buy milk" in a.handle("what's on my to-do list", s).text
    assert a.handle("take a note: parked on level 2", s).text.startswith("Noted: parked on level 2")
    assert "level 2" in a.handle("show my notes", s).text
    assert "call the bank" in a.handle("what are my reminders", s).text
    assert a.handle("mark buy milk as done", s).text == "Done: buy milk. 0 left."
    assert "focus" in a.handle("start a pomodoro", s).text.lower()
    assert "left (block 1 of 4)" in a.handle("pomodoro status", s).text


def test_registry_lists_the_new_tools_with_schemas(cfg, safety):
    reg = Registry(cfg, safety, junk_env={})
    names = {t["name"] for t in reg.describe()}
    assert {"set_reminder", "list_reminders", "cancel_reminder", "snooze_reminder", "add_note", "find_notes",
            "delete_note", "add_todo", "list_todos", "finish_todo", "delete_todo", "focus_timer"} <= names
    assert reg.call("delete_note", {"id": 1}).text == "I couldn't find note #1."
    assert reg.call("set_reminder", {}).text.startswith("set_reminder failed")  # missing argument is reported


def test_server_wires_the_scheduler_to_the_hud(cfg, safety):
    from veda.main import build_server

    class NoLlm:
        def run(self, text, history=None):
            return "ok"

    clock = Clock(datetime.now())
    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, clock))
    cfg["voice"]["speak"] = False
    app, service = build_server(cfg, voice=False, assistant=Assistant(cfg, safety, reg, llm=NoLlm()))
    assert service is None and isinstance(app.state.scheduler, Scheduler)
    reg.prod.reminders.add("stand up", clock() + timedelta(minutes=1))
    clock.advance(minutes=2)
    assert app.state.scheduler.tick() == 1
    events = app.state.hub.since(0)[1]
    assert events[-1]["type"] == "reminder" and events[-1]["text"] == "stand up"
    assert reg.prod.last_reminder_id == events[-1]["id"]  # "snooze" now knows which reminder to move
    reg.dev.notify("The model x finished downloading.")  # background jobs (model downloads) reach the HUD too
    assert app.state.hub.since(0)[1][-1] == {"type": "notice", "text": "The model x finished downloading."}


def test_briefing_mentions_reminders_and_todos(cfg):
    from veda.hud import HudService

    hud = HudService(cfg, snapshot=lambda: {"cpu_percent": 5, "ram": {"percent": 40}, "disks": [
        {"mount": "C:\\", "percent": 50}], "battery": None, "uptime_sec": 60},
        temps=lambda: {"available": False, "sensors": []})
    base = len(hud.briefing()["lines"])
    prod = Productivity(cfg)
    prod.set_reminder("remind me in 1 hour to stretch")
    prod.add_todo("buy milk")
    lines = hud.briefing()["lines"]
    assert len(lines) >= base + 1 and any("open to-do" in line for line in lines)


def test_reminder_text_keeps_words_like_reminder_and_timer(prod):
    assert "test the reminder - " in prod.set_reminder("remind me in 1 minute to test the reminder")[0]
    assert "check the timer - " in prod.set_reminder("remind me at 5 pm to check the timer")[0]
    assert "Time to wake up - " in prod.set_reminder("wake me up at 7 am")[0]
    assert "call mom - " in prod.set_reminder("set a reminder to call mom at 6 pm")[0]
    assert "pay rent - " in prod.set_reminder("reminder: pay rent tomorrow at 10")[0]
