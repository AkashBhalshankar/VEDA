"""Self-correcting speech: fix near-miss words safely, and learn from the conversation."""

import pytest

from veda.agent.assistant import Session
from veda.voice.correct import Corrector, hint_prompt, similarity, skeleton


@pytest.fixture
def corr(cfg):
    from veda import db
    db.init_db(cfg["paths"]["db_file"])
    clock = [1000.0]
    c = Corrector(cfg, clock=lambda: clock[0])
    c.tick = lambda s: clock.__setitem__(0, clock[0] + s)
    return c


def test_sounds_alike():
    assert skeleton("recall") == skeleton("record") or similarity("recall", "record") >= 0.72
    assert similarity("recall", "record") >= 0.72
    assert similarity("weather", "record") < 0.72


def test_fixes_the_real_mishearing(corr):
    fixed, how = corr.fix("Curio open camera recall myself")
    assert how == "guessed" and "record" in fixed
    fixed, how = corr.fix("open camera and recall my video")
    assert how == "guessed" and "record my video" in fixed


@pytest.mark.parametrize("text", ["what is the weather today", "tell me a joke", "I need to recall my childhood",
                                  "open camera", "how are you", "write me a poem about rain"])
def test_normal_sentences_are_never_rewritten(corr, text):
    assert corr.fix(text) == (text, "")


def test_explicit_correction_learns_at_once(corr):
    corr.observe("pass the recording", "pass the recording", "", "llm")
    meant = corr.explicit("No, I said pause the recording")
    assert meant == "pause the recording"
    assert corr.fix("pass the recording")[0] == "pause the recording"
    assert corr.fix("pass the salt please")[0] == "pass the salt please"  # a taught word never makes up a command
    corr.forget()
    assert corr.fix("pass the recording")[1] != "learned"


def test_unclear_then_clear_teaches_after_two_times(corr):
    corr.observe("stop the rickording", "stop the rickording", "", "llm")
    corr.tick(10)
    corr.observe("stop the recording", "stop the recording", "", "desktop")
    assert corr.learned()["words"]["rickording"]["n"] == 1  # one example is not enough to rewrite on
    corr.tick(100)
    corr.observe("stop the rickording", "stop the rickording", "", "llm")
    corr.tick(5)
    corr.observe("stop the recording", "stop the recording", "", "desktop")
    assert corr.learned()["words"]["rickording"]["n"] == 2
    assert corr.fix("stop the rickording") == ("stop the recording", "learned")


def test_a_late_followup_is_not_linked(corr):
    corr.observe("hello there friend", "hello there friend", "", "llm")
    corr.tick(500)
    corr.observe("hello there friend ok", "hello there friend ok", "", "desktop")
    assert corr.learned() == {"words": {}, "phrases": {}}


def test_a_guess_that_works_twice_is_remembered(corr):
    corr.observe("open camera recall myself", "open camera record myself", "guessed", "desktop")
    corr.observe("open camera recall myself", "open camera record myself", "guessed", "desktop")
    assert corr.learned()["words"]["recall"] == {"to": "record", "n": 2}
    assert corr.fix("recall myself now")[1] == "learned"


def test_hint_prompt_lists_the_commands():
    assert "open camera" in hint_prompt() and hint_prompt().startswith("Hey Veda")


def test_pipeline_uses_the_fix_and_the_explicit_correction(cfg):
    from veda.voice.pipeline import VoicePipeline

    class Fake:
        def __init__(self):
            self.heard = []
            self.llm = None

        def handle(self, text, session, on_sentence=None):
            self.heard.append(text)
            from veda.agent.assistant import Reply
            return Reply("ok", "desktop" if "record" in text else "llm")

    class Silent:
        def speak(self, *a, **k):
            pass

        def stop(self):
            pass

    from veda import db
    db.init_db(cfg["paths"]["db_file"])
    cfg["voice"]["speak"] = False
    a = Fake()
    p = VoicePipeline(cfg, a, stt=object(), translator=object(), speaker=Silent(), player=Silent())
    p.respond("open camera recall myself", "en", Session())
    assert "record" in a.heard[-1]
    p.respond("start the rickording", "en", Session())
    p.respond("No, I said start the recording", "en", Session())
    assert a.heard[-1] == "start the recording"
