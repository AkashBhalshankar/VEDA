# covers: P1, F2, F3, F4
"""System test with the real speech models (skipped when they are not installed, e.g. in CI).

Piper speaks a command, the real pipeline (VAD, Whisper, NLLB) hears it and the assistant answers.
"""

import wave
from pathlib import Path

import numpy as np
import pytest

from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.config import load_config
from veda.doctor import check_voice_models
from veda.voice.audio import load_audio
from veda.voice.pipeline import VoicePipeline

REPO = Path(__file__).resolve().parents[1]
REAL = load_config(REPO / "veda.yaml")
REAL["voice"]["language"] = "auto"  # these tests cover language detection, whatever veda.yaml pins
pytestmark = pytest.mark.skipif(check_voice_models(REAL).status != "ok", reason="voice models not installed")


class NoLlm:
    def run(self, text):
        raise ConnectionError("no LLM in this test")


class SilentPlayer:
    def play(self, audio, rate):
        self.last = (len(audio), rate)

    def stop(self):
        pass

    def wait(self):
        pass


@pytest.fixture(scope="module")
def pipeline_parts():
    """Real models loaded once for the module."""
    from veda.voice.stt import SpeechToText
    from veda.voice.translate import Translator
    from veda.voice.tts import Speaker

    player = SilentPlayer()
    return {"stt": SpeechToText(REAL), "translator": Translator(REAL), "speaker": Speaker(REAL, player),
            "player": player}


def say(parts, text, lang, tmp_path, noise=0.0):
    """Synthesize speech with Piper and load it back as 16 kHz audio (optionally with background noise)."""
    audio, rate = parts["speaker"].synthesize(text, lang)
    path = tmp_path / f"{lang}.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audio.tobytes())
    clip = load_audio(str(path))
    clip = np.concatenate([np.zeros(8000, np.float32), clip, np.zeros(8000, np.float32)])
    if noise:
        clip = clip + np.random.default_rng(1).normal(0, noise, clip.size).astype(np.float32)
    return clip


@pytest.fixture
def pipeline(cfg, safety, pipeline_parts, monkeypatch):
    from veda.tools import health

    monkeypatch.setattr(health, "snapshot", lambda: {"cpu_percent": 12, "ram": {"percent": 77}, "disks": [],
                                                     "battery": {"percent": 87, "plugged": True}, "uptime_sec": 60})
    cfg["voice"] = REAL["voice"]
    assistant = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    return VoicePipeline(cfg, assistant, **pipeline_parts)


def test_spoken_english_command_end_to_end(pipeline, pipeline_parts, tmp_path):
    turn = pipeline.process(say(pipeline_parts, "How is my computer doing?", "en", tmp_path, noise=0.01), Session())
    assert not turn.unclear, turn
    assert turn.language == "en" and "computer" in turn.heard.lower()
    assert turn.reply.startswith("CPU 12%")
    assert pipeline_parts["player"].last[0] > 0  # reply was synthesized for playback


def test_spoken_telugu_command_end_to_end(pipeline, pipeline_parts, tmp_path):
    turn = pipeline.process(say(pipeline_parts, "నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది?", "te", tmp_path, noise=0.01), Session())
    assert not turn.unclear, turn
    assert turn.language == "te" and "computer" in turn.english.lower()
    assert turn.reply.startswith("CPU 12%")
    assert any("ఀ" <= ch <= "౿" for ch in turn.spoken)  # reply spoken back in Telugu script


def test_silence_is_unclear(pipeline):
    assert pipeline.process(np.zeros(32000, np.float32), Session()).unclear


def test_wake_phrase_and_command_with_real_models(pipeline, pipeline_parts, tmp_path):
    from veda.voice.wake import WakeDetector

    detector = WakeDetector(pipeline_parts["stt"], ["hey veda", "rey veda", "hey", "rey"])
    speech, _ = pipeline.prepare(say(pipeline_parts, "Hey Veda, clean junk", "en", tmp_path, noise=0.003))
    wake = detector.detect(speech)
    assert wake.woken and "junk" in wake.command.lower()
    other, _ = pipeline.prepare(say(pipeline_parts, "The weather is nice today.", "en", tmp_path, noise=0.003))
    assert detector.detect(other).woken is False
