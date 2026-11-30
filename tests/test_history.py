"""Conversation history: saved locally, recalled by voice, forgotten on request."""

from datetime import datetime, timedelta

import pytest

from veda import db
from veda.agent.router import route
from veda.history import History


@pytest.fixture
def hist(cfg):
    db.init_db(cfg["paths"]["db_file"])
    clock = [datetime(2026, 11, 30, 18, 0)]
    h = History(cfg, now=lambda: clock[0])
    h.tick = lambda **kw: clock.__setitem__(0, clock[0] + timedelta(**kw))
    return h


def test_saves_and_recalls_the_last_conversation(hist):
    hist.add("open camera", "Opening the Camera.", "open_app")
    hist.tick(minutes=2)
    hist.add("what is my disk usage", "C: is 98 percent full.", "disk_usage")
    hist.tick(hours=5)  # a long pause: a new conversation
    hist.add("use a female voice", "Okay, this is Jenny.", "voice_switch")
    hist.add("tell me a joke", "Why did the CPU cross the road?", "fun_joke")
    text, data = hist.recall("what was my last conversation")
    assert "use a female voice" in text and "Jenny" in text and len(data["conversation"]) == 2
    assert data["screen"] == "activity"


def test_recall_by_day_and_by_topic(hist):
    hist.add("note that the report is due Friday", "Noted.", "add_note")
    hist.tick(hours=24)
    hist.add("hello", "Hey!", "smalltalk")
    assert "report is due Friday" in hist.recall("what did we talk about yesterday")[0]
    assert "report" in hist.recall("what did I say about the report")[0]
    assert "don't remember talking about banana" in hist.recall("what did I say about banana")[0]


def test_nothing_saved_and_switched_off(cfg, hist):
    assert "don't have any conversation" in hist.recall("what was my last conversation")[0]
    cfg.setdefault("history", {})["enabled"] = False
    off = History(cfg)
    off.add("hi", "hello", "smalltalk")
    assert off.count() == 0 and "switched off" in off.recall("last conversation")[0]


def test_secrets_and_meta_turns_are_never_saved(hist):
    hist.add("my password is hunter2", "ok", "llm")
    hist.add("what was my last conversation", "...", "history_recall")
    hist.add("yes", "Done.", "confirm")
    assert hist.count() == 0


def test_forget_wipes_everything(hist):
    hist.add("open camera", "Opening the Camera.", "open_app")
    text, data = hist.forget()
    assert data["cleared"] == 1 and hist.count() == 0 and "nothing saved" in hist.forget()[0]


def test_old_turns_are_pruned(cfg):
    db.init_db(cfg["paths"]["db_file"])
    cfg.setdefault("history", {})["keep_days"] = 30
    t = [datetime(2026, 1, 1)]
    h = History(cfg, now=lambda: t[0])
    h.add("ancient", "old", "llm")
    t[0] = datetime(2026, 6, 1)
    for i in range(50):
        h.add(f"turn {i}", "ok", "llm")
    assert all(r["user_text"] != "ancient" for r in h.recent(100))


def test_the_assistant_logs_each_turn(cfg, safety):
    from veda.agent.assistant import Assistant, Session
    from veda.agent.registry import Registry

    class NoLlm:
        def run(self, text, history=None):
            return "llm"

    db.init_db(cfg["paths"]["db_file"])
    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    a.handle("hello", Session())
    assert [r["user_text"] for r in a.registry.history.recent()] == ["hello"]


@pytest.mark.parametrize("text,intent", [
    ("what was my last conversation", "history_recall"), ("what did we talk about yesterday", "history_recall"),
    ("what did I say about the report", "history_recall"), ("forget our conversations", "history_clear"),
    ("clear my conversation history", "history_clear"),
])
def test_phrases(text, intent):
    assert route(text).name == intent
