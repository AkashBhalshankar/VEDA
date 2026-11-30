"""Dictation, explain-the-screen, clipboard helper and the study coach (the language model and keyboard are fakes)."""

import json

import pytest

from veda.agent.router import route
from veda.productivity.assist import Dictation, clip_assist, dictated, explain_screen
from veda.productivity.coach import StudyCoach, parse_qa, parse_topic


@pytest.mark.parametrize("text,name", [
    ("start dictation", "dictation_start"), ("dictate", "dictation_start"), ("stop dictation", "dictation_stop"),
    ("quiz me on photosynthesis", "study_quiz"), ("next question", "study_quiz"), ("test me", "study_quiz"),
    ("my answer is mitochondria", "study_answer"), ("answer: 42", "study_answer"), ("I give up", "study_reveal"),
    ("what's the answer", "study_reveal"), ("quiz score", "study_score"),
    ("summarize what I copied", "clip_assist"), ("translate my clipboard to hindi", "clip_assist"),
    ("fix the grammar of what i copied", "clip_assist"), ("explain my screen", "explain_screen"),
    ("good morning", "good_morning"), ("good morning veda", "good_morning"),  # noqa: E501
    ("what did I copy", "clipboard_history"), ("what's on my screen", "read_screen"),
])
def test_routes(text, name):
    assert route(text).name == name


def test_answer_without_a_colon_is_not_a_quiz_answer():
    assert route("answer my question about taxes") is None or route("answer my question about taxes").name != "study_answer"  # noqa: E501


def test_dictation_types_each_chunk_and_stops_on_command():
    pasted = []
    d = Dictation(paste=lambda t: pasted.append(t) or True)
    assert "Dictation is on" in d.start()[0]
    reply, kind, data = d.feed("Dear sir, new line I am writing to you.")
    assert kind == "dictation_text" and data["spoken"] == "" and pasted == ["Dear sir,\nI am writing to you. "]
    assert d.feed("stop dictation")[1] == "dictation_stop" and not d.active
    assert dictated("one new paragraph two") == "one\n\ntwo "


def test_dictation_stops_if_typing_fails():
    def boom(_t):
        raise OSError("locked")

    d = Dictation(paste=boom)
    d.start()
    reply, kind, _ = d.feed("hello")
    assert kind == "dictation_stop" and not d.active and "couldn't type" in reply


def test_explain_screen_and_clipboard_helper():
    ask = lambda system, user: "It is a Python error: the name is not defined."  # noqa: E731
    text, data = explain_screen("NameError: name 'x' is not defined", ask)
    assert "Python error" in text and "NameError" in data["screen_text"]
    assert "can't see any text" in explain_screen("  ", ask)[0]
    assert "isn't reachable" in explain_screen("hello", lambda s, u: None)[0]

    clip = {"v": "teh quick brown fox"}
    asked = []
    fixer = lambda system, user: asked.append(system) or "The quick brown fox."  # noqa: E731
    out, data = clip_assist("fix what I copied", fixer, lambda: clip["v"], lambda t: clip.update(v=t) or True)
    assert clip["v"] == "The quick brown fox." and "on your clipboard" in out and "grammar" in asked[0]
    out, _ = clip_assist("translate what i copied to hindi", fixer, lambda: "hello", lambda t: True)
    assert "Hindi" in asked[1]
    assert "no text" in clip_assist("summarize my clipboard", fixer, lambda: "", lambda t: True)[0]
    assert "Tell me what" in clip_assist("do the clipboard", fixer, lambda: "x", lambda t: True)[0]


def test_parsers():
    assert parse_topic("quiz me on cell biology") == "cell biology"
    assert parse_topic("quiz me") == ""
    assert parse_qa("QUESTION: What is DNA?\nANSWER: A molecule carrying genes.") == ("What is DNA?", "A molecule carrying genes.")  # noqa: E501
    assert parse_qa("nonsense") is None


def test_coach_asks_grades_and_tracks_weak_topics(tmp_path):
    replies = iter(["QUESTION: What does a CPU do?\nANSWER: It runs instructions.", "CORRECT Yes, it runs instructions.",  # noqa: E501
                    "QUESTION: What is RAM?\nANSWER: Short-term memory.", "WRONG RAM is short-term memory.",
                    "QUESTION: What is ROM?\nANSWER: Read-only memory.", "WRONG It is read-only memory."])
    coach = StudyCoach(lambda s, u: next(replies), tmp_path / "quiz.json", plan_topic=lambda: "computers")
    q, data = coach.quiz("quiz me")
    assert "CPU" in q and data["spoken"].startswith("Question")
    assert coach.answer("my answer is it runs instructions")[0].startswith("Correct")
    coach.quiz("next question")
    assert coach.answer("the answer is storage")[0].startswith("Not quite")
    coach.quiz("next question")
    assert "The answer is: Read-only memory." in coach.reveal()[0]
    assert "no question waiting" in coach.answer("hmm")[0]
    assert "Revise computers" in coach.score()[0]
    assert json.loads((tmp_path / "quiz.json").read_text())["topics"]["computers"]["asked"] == 3


def test_coach_without_topic_or_model(tmp_path):
    assert "What should I quiz" in StudyCoach(lambda s, u: None, tmp_path / "q.json").quiz("quiz me")[0]
    assert "isn't answering" in StudyCoach(lambda s, u: None, tmp_path / "q.json", lambda: "x").quiz("quiz me")[0]


def test_dictation_through_the_assistant(cfg, safety):
    from veda.agent.assistant import Assistant, Session
    from veda.agent.registry import Registry

    class NoLlm:
        def is_chat(self, _t):
            return False

    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    pasted = []
    a.registry.dictation._paste = lambda t: pasted.append(t) or True
    s = Session()
    assert a.handle("start dictation", s).intent == "dictation_start" and a.dictating()
    r = a.handle("open the camera and record", s)  # typed as said, not obeyed
    assert r.intent == "dictation_text" and pasted == ["open the camera and record "]
    assert a.handle("stop dictation", s).intent == "dictation_stop" and not a.dictating()
