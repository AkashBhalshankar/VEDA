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
