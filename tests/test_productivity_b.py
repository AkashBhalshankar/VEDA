"""Phase 6, slice B: expenses, journal and the preparation tracker."""
# covers: F1, F2, F3, F4, P1

from contextlib import closing
from datetime import datetime, timedelta

import pytest

from veda import db
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.productivity.actions import Productivity
from veda.productivity.ledger import categorize, money, parse_expense, period
from veda.productivity.prep import hours_text, parse_goal_text, parse_minutes
from veda.voice.tts import speakable

NOW = datetime(2026, 11, 30, 10, 0)  # a Monday


class Clock:
    def __init__(self, start=NOW):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def prod(cfg, clock):
    return Productivity(cfg, clock)


# ---- expenses -------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,amount,note,category", [
    ("spent 200 on lunch", 200, "lunch", "food"),
    ("I paid 1,200 for rent", 1200, "rent", "bills"),
    ("add expense 500 for groceries", 500, "groceries", "groceries"),
    ("log an expense of 75.50 for coffee", 75.5, "coffee", "food"),
    ("I bought coffee for 150", 150, "coffee", "food"),
    ("spent rs 50 on tea", 50, "tea", "food"),
    ("spent 300 rupees on uber", 300, "uber", "travel"),
    ("I spent 999 on a new shirt yesterday", 999, "new shirt", "shopping"),
    ("spent 40 on stuff", 40, "stuff", "other"),
    ("spent 500", 500, "expense", "other"),
])
def test_parse_expense(text, amount, note, category):
    assert parse_expense(text) == (amount, note, category)


def test_parse_expense_needs_an_amount_and_categories_and_money():
    assert parse_expense("I bought some coffee") is None and parse_expense("spent 0 on nothing") is None
    assert categorize("netflix subscription") == "entertainment" and categorize("zzz") == "other"
    assert money(200) == "Rs 200" and money(12400) == "Rs 12,400" and money(75.5) == "Rs 75.50"


def test_periods():
    day = datetime(2026, 11, 30)
    assert period("today", NOW) == (day, day + timedelta(days=1), "today")
    assert period("yesterday", NOW)[2] == "yesterday" and period("this week", NOW)[0] == day
    lw = period("last week", NOW)
    assert lw[0] == day - timedelta(days=7) and lw[1] == day
    assert period("this month", NOW)[:2] == (datetime(2026, 11, 1), datetime(2026, 12, 1))
    assert period("last month", NOW)[:2] == (datetime(2026, 10, 1), datetime(2026, 11, 1))
    assert period("how much in total", NOW) == (None, None, "in total")


def test_expense_words(prod, clock):
    assert "How much was it" in prod.add_expense("I bought coffee")[0]
    assert prod.add_expense("spent 200 on lunch")[0] == "Logged Rs 200 for lunch (food). Today: Rs 200. (#1)"
    assert prod.add_expense("paid 150 for coffee")[0].startswith("Logged Rs 150 for coffee (food). Today: Rs 350.")
    assert "Yesterday: Rs 999" in prod.add_expense("I spent 999 on a new shirt yesterday")[0]
    prod.add_expense("paid 12000 for rent")
    text, data = prod.expense_summary("how much did I spend today")
    assert text.startswith("You spent Rs 12,350 today, 3 expenses.") and "Top: bills Rs 12,000" in text
    assert data["count"] == 3
    assert prod.expense_summary("how much did I spend on food")[0] == "You spent Rs 350 on food in total, 2 expenses."
    assert "this month" in prod.expense_summary("what did I spend this month")[0]
    assert prod.expense_summary("how much on travel this week")[0] == "No expenses on travel this week."
    listing = prod.list_expenses("")[0]
    assert listing.startswith("Latest expenses (in total):") and "Mon 30 Nov" in listing and "rent (bills)" in listing
    assert "Deleted expense #1: Rs 200 for lunch." == prod.delete_expense(1)[0]
    assert "couldn't find" in prod.delete_expense(1)[0]
    clock.advance(days=40)
    assert prod.expense_summary("this month")[0] == "No expenses this month."
    assert prod.list_expenses("today")[0] == "No expenses today."


def test_money_is_spoken_as_rupees():
    assert speakable("Logged Rs 1,200 for rent (bills). Today: Rs 350.") == \
        "Logged 1200 rupees for rent (bills). Today: 350 rupees."
    assert speakable("file_name.pdf costs 5 MB") == "file name.pdf costs 5 megabytes"


# ---- journal --------------------------------------------------------------------------------------


def test_journal_words(prod, clock):
    assert "What would you like" in prod.add_journal("journal:")[0]
    assert prod.add_journal("journal: today was productive, fixed the voice bug")[0] == \
        "Saved to your journal, Mon 30 Nov. (#1)"
    prod.add_journal("dear diary I finally understood transformers")
    prod.add_journal("write in my journal that I felt great")
    text, rows = prod.read_journal("")
    assert text.startswith("Journal (latest):") and len(rows) == 3
    assert "I felt great" in text and "today was productive, fixed the voice bug" in text
    assert "finally understood transformers" in text
    assert prod.read_journal("today")[0].startswith("Journal (today):")
    assert prod.read_journal("yesterday")[0] == "Nothing in your journal yesterday."
    clock.advance(days=3)
    assert prod.read_journal("this week")[1][0]["text"] == "I felt great"


def test_empty_journal(prod):
    assert prod.read_journal("")[0] == "Your journal is empty."


# ---- preparation tracker --------------------------------------------------------------------------


@pytest.mark.parametrize("text,minutes", [
    ("45 minutes", 45), ("2 hours", 120), ("an hour", 60), ("half an hour", 30), ("1.5 hours", 90),
    ("1 hour 30 minutes", 90), ("two hours", 120), ("20 mins", 20), ("1h 15m", 75)])
def test_parse_minutes(text, minutes):
    assert parse_minutes("I studied transformers for " + text) == minutes


def test_parse_minutes_none_and_hours_text():
    assert parse_minutes("I studied a lot") is None
    assert hours_text(45) == "45 min" and hours_text(120) == "2 h" and hours_text(200) == "3 h 20 min"


@pytest.mark.parametrize("text,name,due", [
    ("start preparing for the GATE exam by 15 March", "GATE exam", datetime(2027, 3, 15, 9)),
    ("I'm preparing for the AI engineer interview", "AI engineer interview", None),
    ("create a preparation goal for System Design", "System Design", None),
    ("start a prep plan for DSA before 20 December", "DSA", datetime(2026, 12, 20, 9)),
    ("I want to prepare for UPSC", "UPSC", None),
])
def test_parse_goal_text(text, name, due):
    got_name, got_due = parse_goal_text(text, NOW)
    assert got_name == name and got_due == due


def test_prep_journey(prod, clock):
    assert "no preparation goals" in prod.prep_status("")[0]
    assert "What are you preparing for" in prod.prep_add_goal("start a prep goal")[0]
    assert "no preparation goal yet" in prod.prep_add_topics("add topics transformers")[0]
    text, data = prod.prep_add_goal("start preparing for the AI engineer interview by 15 December")
    assert text == ("Started a preparation goal: AI engineer interview, due Tue 15 Dec 2026 (15 days). "
                    "Add topics with 'add topics A, B and C to AI engineer interview'.")
    assert "Updated your preparation goal" in prod.prep_add_goal("start preparing for the AI engineer interview")[0]
    assert prod.prep_add_topics("add topics transformers, RAG and agents, system design")[0] == \
        "Added 4 topics to AI engineer interview."
    assert "(1 already there)" in prod.prep_add_topics("add topics transformers and evaluation to the interview")[0]
    assert "Which topics" in prod.prep_add_topics("add topics")[0]

    # study time
    assert "For how long" in prod.prep_log("I studied transformers")[0]
    out = prod.prep_log("I studied transformers for 45 minutes")[0]
    assert out == "Logged 45 min on transformers (AI engineer interview). This week: 45 min. Streak: 1 day."
    assert prod.prep.topics()[0]["status"] == "learning"  # studying starts a topic
    clock.advance(days=1)
    assert prod.prep_log("log 2 hours on system design")[0].endswith("This week: 2 h 45 min. Streak: 2 days.")

    # marking
    assert prod.prep_mark("mark transformers as learned")[0] == "Marked transformers as learned."
    assert prod.prep_mark("I revised transformers")[0] == "Revision noted for transformers - revised 1 time."
    assert prod.prep_mark("mark transformers as learning")[0] == "Marked transformers as in progress."
    assert "Which topic" in prod.prep_mark("mark zzz as learned")[0]

    # reports
    status, data = prod.prep_status("")
    first = status.splitlines()[0]
    assert first.startswith("AI engineer interview: 0% (0 of 5 topics), 14 days left, ") and "this week" in first
    prod.prep_mark("mark transformers as learned")
    assert "20% (1 of 5 topics)" in prod.prep_status("interview")[0]
    assert "Study streak: 2 days." in status
    nxt = prod.prep_next("")[0]
    assert nxt.startswith("I'd study next: system design (learning)")  # in-progress topics come first
    assert prod.prep.streak() == 2
    clock.advance(days=5)
    assert prod.prep.streak() == 0  # a gap breaks the streak


def test_prep_goal_choice_between_several_goals(prod):
    prod.prep_add_goal("start preparing for GATE")
    prod.prep_add_goal("start preparing for the interview")
    assert "Which goal" in prod.prep_add_topics("add topics algebra")[0]
    assert prod.prep_add_topics("add topics algebra and calculus to GATE")[0] == "Added 2 topics to GATE."
    assert prod.prep_add_topics("add topic recursion for the interview")[0] == "Added 1 topic to interview."
    status = prod.prep_status("")[0]
    assert "GATE: 0% (0 of 2 topics)" in status and "interview: 0% (0 of 1 topics)" in status
    assert prod.prep_next("GATE")[0].startswith("I'd study next: algebra (todo), calculus (todo)")
    assert prod.prep_log("I studied algebra for 1 hour")[0].startswith("Logged 1 h on algebra (GATE).")


def test_prep_next_with_nothing_to_study(prod):
    assert "Nothing left" in prod.prep_next("")[0]


def test_ambiguous_topics_are_not_guessed(prod):
    prod.prep_add_goal("start preparing for exams")
    prod.prep_add_topics("add topics graph theory, graph databases")
    assert "Which topic" in prod.prep_mark("mark graph as learned")[0]
    assert "Marked graph theory as learned." == prod.prep_mark("mark graph theory as learned")[0]


def test_mark_done_falls_back_to_prep_topics(prod):
    prod.prep_add_goal("start preparing for the interview")
    prod.prep_add_topics("add topics transformers and agents")
    prod.add_todo("buy milk")
    assert prod.finish_todo("buy milk")[0] == "Done: buy milk. 0 left."
    assert prod.finish_todo("transformers")[0] == "Marked transformers as learned."
    assert "don't see" in prod.finish_todo("zzz")[0]


def test_briefing_lines_show_prep_and_streak(prod, cfg):
    from veda.hud import HudService

    prod.prep_add_goal("start preparing for GATE by 15 March")
    prod.prep_add_topics("add topics algebra and calculus")
    prod.prep_log("I studied algebra for 30 minutes")
    summary = prod.summary()
    assert summary["prep"][0].startswith("GATE: 0% prepared, ") and summary["prep"][-1] == "Study streak: 1 day"
    hud = HudService(cfg, snapshot=lambda: {"cpu_percent": 5, "ram": {"percent": 40}, "disks": [
        {"mount": "C:\\", "percent": 50}], "battery": None, "uptime_sec": 60},
        temps=lambda: {"available": False, "sensors": []})
    assert any(line.startswith("GATE:") for line in hud.briefing()["lines"])


# ---- schema ---------------------------------------------------------------------------------------


def test_schema_upgrades_from_version_2(tmp_path):
    from veda.db.schema import MIGRATIONS

    path = tmp_path / "veda.db"
    with closing(db.connect(path)) as conn:
        conn.executescript(MIGRATIONS[1] + MIGRATIONS[2])
        conn.execute("PRAGMA user_version = 2")
        conn.execute("INSERT INTO expenses(ts, amount, category, note) VALUES('2026-01-01 00:00:00', 5, 'food', 'x')")
        conn.commit()
    assert db.init_db(path) == db.SCHEMA_VERSION >= 3
    with closing(db.connect(path)) as conn:
        for table in ("journal", "prep_goals", "prep_topics", "prep_log"):
            conn.execute(f"SELECT * FROM {table}").fetchall()
        assert conn.execute("SELECT amount FROM expenses").fetchone()[0] == 5


# ---- router and assistant -------------------------------------------------------------------------


@pytest.mark.parametrize("text,name", [
    ("spent 200 on lunch", "add_expense"), ("I paid 1200 for rent", "add_expense"),
    ("add expense 500 for groceries", "add_expense"), ("I bought coffee for 150", "add_expense"),
    ("how much did I spend this month", "expense_summary"), ("how much did I spend on food", "expense_summary"),
    ("show my expenses", "list_expenses"), ("delete expense 3", "delete_expense"),
    ("journal: today was productive", "add_journal"), ("dear diary I fixed the bug", "add_journal"),
    ("write in my journal that I felt great", "add_journal"), ("read my journal", "read_journal"),
    ("what did I write yesterday", "read_journal"),
    ("start preparing for the GATE exam by 15 March", "prep_add_goal"),
    ("I'm preparing for the AI engineer interview", "prep_add_goal"),
    ("add topics transformers, RAG and agents to GATE", "prep_add_topics"),
    ("I studied transformers for 45 minutes", "prep_log"), ("log 2 hours on system design", "prep_log"),
    ("I spent an hour on DSA", "prep_log"),
    ("mark transformers as learned", "prep_mark"), ("I revised transformers", "prep_mark"),
    ("how is my preparation going", "prep_status"), ("prep status", "prep_status"),
    ("what should I study today", "study_today"),
    # not hijacked
    ("mark buy milk as done", "finish_todo"), ("I finished the report", "finish_todo"),
    ("add a task study dsa", "add_todo"), ("remind me to study at 6 pm", "set_reminder"),
    ("what's on my to-do list", "list_todos"), ("I'm so tired", "smalltalk"), ("find the invoice", "search_files"),
])
def test_router_slice_b(text, name):
    assert route(text).name == name


@pytest.mark.parametrize("text", ["I spent 20 minutes walking", "I paid 30 minutes", "spent time with friends",
                                  "how much RAM am I using"])
def test_router_does_not_mistake_time_for_money(text):
    assert route(text) is None or route(text).name not in ("add_expense", "expense_summary")


def test_router_passes_the_sentence_and_ids():
    assert route("spent 200 on lunch").args == {"text": "spent 200 on lunch"}
    assert route("delete expense 12").args == {"id": 12}


def test_assistant_end_to_end_without_the_llm(cfg, safety, clock):
    class NoLlm:
        def run(self, text, history=None):
            raise AssertionError("the LLM must not be needed")

    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, clock))
    a, s = Assistant(cfg, safety, reg, llm=NoLlm()), Session()
    say = lambda t: a.handle(t, s).text  # noqa: E731
    assert say("spent 200 on lunch").startswith("Logged Rs 200 for lunch (food)")
    assert say("how much did I spend today").startswith("You spent Rs 200 today")
    assert say("journal: wrote the tracker").startswith("Saved to your journal")
    assert "wrote the tracker" in say("read my journal")
    assert say("start preparing for the GATE exam by 15 March").startswith("Started a preparation goal: GATE exam")
    assert say("add topics algebra, calculus and probability").startswith("Added 3 topics to GATE exam")
    assert say("I studied algebra for 45 minutes").startswith("Logged 45 min on algebra (GATE exam)")
    assert "GATE exam: 0% (0 of 3 topics)" in say("how is my preparation going")
    assert say("mark algebra as learned") == "Marked algebra as learned."
    assert say("what should I study next").startswith("I'd study next:")
    assert say("delete expense 1").startswith("Deleted expense #1")


def test_registry_has_the_slice_b_tools(cfg, safety):
    reg = Registry(cfg, safety, junk_env={})
    names = {t["name"] for t in reg.describe()}
    assert {"add_expense", "expense_summary", "list_expenses", "delete_expense", "add_journal", "read_journal",
            "prep_add_goal", "prep_add_topics", "prep_log", "prep_mark", "prep_status", "prep_next"} <= names
    assert reg.call("delete_expense", {"id": 99}).text == "I couldn't find expense #99."
    assert "no preparation goals" in reg.call("prep_status", {}).text
    assert reg.call("expense_summary", {}).text == "No expenses in total."


def test_streak_wording_is_singular_for_one_day(prod):
    prod.prep_add_goal("start preparing for GATE")
    prod.prep_log("I studied algebra for 20 minutes")
    assert "Study streak: 1 day." in prod.prep_status("")[0]
