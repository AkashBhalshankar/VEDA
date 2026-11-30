"""The JARVIS / friendly persona: wording, address, and safe-to-speak output."""

import numpy as np

from veda import persona
from veda.voice.tts import Speaker


def test_jarvis_is_default_and_uses_the_address():
    cfg = {"address": "sir", "user_name": "Akash"}
    assert persona.address(cfg) == "sir"
    assert persona.line(cfg, "wake") == "Yes, sir?"
    assert persona.line(cfg, "thinking") == "One moment, sir."
    assert "sir" in persona.smalltalk(cfg, "greeting", 0)
    assert persona.ack(cfg, 0) == "Certainly, sir."
    assert "JARVIS" in persona.system_prompt(cfg) and "'sir'" in persona.system_prompt(cfg)


def test_address_falls_back_to_name_then_sir():
    assert persona.address({"address": "", "user_name": "Akash"}) == "Akash"
    assert persona.address({}) == "sir"
    assert persona.address({"address": "boss"}) == "boss"


def test_friendly_persona_is_the_old_casual_voice():
    cfg = {"persona": "friendly", "user_name": "Akash", "address": ""}
    assert persona.line(cfg, "wake") == "Yes?" and persona.ack(cfg, 3) == ""
    assert persona.smalltalk(cfg, "greeting", 0) == "Hey Akash! What can I do for you?"
    assert "friend" in persona.system_prompt(cfg)


def test_unknown_persona_and_kind_fall_back():
    assert persona.persona({"persona": "nope"}) is persona.PERSONAS["jarvis"]
    cfg = {"address": "sir"}
    assert persona.smalltalk(cfg, "no-such-kind", 0) == persona.smalltalk(cfg, "greeting", 0)


def test_is_bye_recognizes_goodbyes_of_every_persona():
    assert persona.is_bye("Very good, Akash. I'll be here when you need me.")
    assert persona.is_bye("Okay, call me when you need me.")
    assert not persona.is_bye("Certainly, sir. CPU 12%")
    assert not persona.is_bye("")


class _Voice:
    def __init__(self):
        self.config = None

    def synthesize(self, text, syn_config=None):
        from types import SimpleNamespace as NS
        self.config = syn_config
        return iter([NS(audio_int16_array=np.ones(4, np.int16), sample_rate=1000)] * 3)


def test_voice_is_slower_and_pauses_between_sentences(cfg):
    voice = _Voice()
    cfg["voice"]["tts"] = {"length_scale": 1.2, "sentence_pause_sec": 0.5, "lead_in_sec": 0, "tail_sec": 0}
    speaker = Speaker(cfg, player=None, loader=lambda p: voice)
    audio, rate = speaker.synthesize("One. Two. Three.", "en")
    assert rate == 1000 and audio.size == 3 * 4 + 2 * 500  # two 0.5 s pauses between three sentences
    assert voice.config.length_scale == 1.2


def test_audio_gets_a_silent_lead_in_fade_and_tail(cfg):
    class Loud:
        def synthesize(self, text, syn_config=None):
            from types import SimpleNamespace as NS
            return iter([NS(audio_int16_array=np.full(2000, 20000, np.int16), sample_rate=10000)])

    cfg["voice"]["tts"] = {"lead_in_sec": 0.1, "tail_sec": 0.3}
    audio, rate = Speaker(cfg, player=None, loader=lambda p: Loud()).synthesize("Certainly, sir.", "en")
    assert audio.size == 1000 + 2000 + 3000 and audio[:1000].max() == 0 and audio[-3000:].max() == 0
    assert audio[1000] == 0 and 0 < audio[1040] < 20000 and audio[1200] == 20000  # 8 ms fade-in, then full level


# ---- the friend: buddy persona, jokes, wisdom, switching -----------------------------------------------------


def test_buddy_persona_uses_your_name_and_a_warmer_model(cfg):
    from veda import persona as P

    cfg["user_name"], cfg["persona"] = "Akash", "buddy"
    assert P.address(cfg) == "Akash" and P.temperature(cfg) == 0.6
    assert "Akash" in P.line(cfg, "reminder") and P.ack(cfg, 0) == "Sure thing."
    assert "close friend" in P.system_prompt(cfg) and "helpline" in P.system_prompt(cfg)
    assert "never argue" in P.system_prompt(cfg).lower() and "polite" in P.chat_prompt(cfg).lower()
    assert "Catch you later, Akash" in P.smalltalk(cfg, "bye", 0) and P.is_bye(P.smalltalk(cfg, "bye", 0))
    cfg["friend_address"] = "boss"
    assert P.address(cfg) == "boss"
    cfg["persona"] = "jarvis"
    assert P.temperature(cfg) == 0 and P.address(cfg) == "sir"


def test_jokes_wisdom_motivation_never_repeat_until_used_up(cfg):
    import random
    from pathlib import Path

    from veda import db
    from veda.fun import JOKES, MOTIVATION, WISDOM, Fun

    Path(cfg["paths"]["db_file"]).parent.mkdir(parents=True, exist_ok=True)
    db.init_db(cfg["paths"]["db_file"])
    cfg["persona"] = "buddy"
    fun = Fun(cfg, random.Random(1))
    told = [fun.joke() for _ in range(len(JOKES))]
    bodies = {next(j for j in JOKES if j in t) for t in told}
    assert len(bodies) == len(JOKES)  # every joke once, none twice
    assert any(j in fun.joke() for j in JOKES)  # then it starts over
    w = [fun.wisdom() for _ in range(len(WISDOM))]
    assert len({next(q for q, _ in WISDOM if q in t) for t in w}) == len(WISDOM)
    assert any("That's Lao Tzu" in t for t in w) and all(len(t) < 300 for t in w)
    assert any(m in fun.motivate() for m in MOTIVATION)
    cfg["persona"] = "jarvis"
    assert "sir" in " ".join(Fun(cfg, random.Random(2)).joke() for _ in range(6))
    assert all(len(j) < 250 for j in JOKES) and all(len(m) < 220 for m in MOTIVATION)


def test_switching_between_friend_and_jarvis_is_remembered(cfg, safety):
    from pathlib import Path

    from veda import db
    from veda import persona as P
    from veda.agent.assistant import Assistant, Session
    from veda.agent.registry import Registry

    class NoLlm:
        _graph = "built"

        def run(self, text, history=None):
            return "llm"

    cfg["user_name"] = "Akash"
    reg = Registry(cfg, safety, junk_env={})
    a = Assistant(cfg, safety, reg, llm=NoLlm())
    s = Session()
    out = a.handle("talk to me like a friend", s)
    assert out.intent == "persona_switch" and out.text.startswith("Done. Friend mode is on, Akash.")
    assert cfg["persona"] == "buddy" and a.llm._graph is None  # the model is rebuilt with the new character
    assert db.get_setting(cfg["paths"]["db_file"], "persona") == "buddy"
    cfg["persona"] = "buddy"
    assert "Akash" in a.handle("hello", s).text or "you" in a.handle("hello", s).text.lower()
    assert a.handle("tell me a joke", s).intent == "fun_joke"
    assert a.handle("give me some wisdom", s).intent == "fun_wisdom"
    assert a.handle("motivate me", s).intent == "fun_motivate"
    assert a.handle("be formal", s).text.startswith("Very good, sir.")
    assert cfg["persona"] == "jarvis"
    other = {"persona": "jarvis", "paths": cfg["paths"]}
    P.apply_saved(other)
    assert other["persona"] == "jarvis"
    db.set_setting(cfg["paths"]["db_file"], "persona", "buddy")
    P.apply_saved(other)
    assert other["persona"] == "buddy"
    db.set_setting(cfg["paths"]["db_file"], "persona", "nonsense")
    P.apply_saved(other)
    assert other["persona"] == "buddy"
    P.apply_saved({"paths": {"db_file": Path("Z:/no/such/dir/x.db")}})  # no database: no crash
    from veda.fun import Fun

    assert "Which style" in Fun(cfg).switch_style("do something")
