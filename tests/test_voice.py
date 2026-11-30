# covers: F1, F2, F3, F4, P1
"""Voice (Phase 2) with fakes: no mic, speakers or model files needed."""

from types import SimpleNamespace as NS

import numpy as np
import pytest

from tests.conftest import make_file
from veda import persona
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.voice.audio import Player, Recorder
from veda.voice.denoise import denoise
from veda.voice.lazy import Lazy
from veda.voice.pipeline import VoicePipeline, format_turn, run_loop, spoken_summary
from veda.voice.stt import SpeechToText, pick_language
from veda.voice.translate import Translator, detect_script
from veda.voice.tts import Speaker, speakable
from veda.voice.vad import speech_only

SR = 16000


# ---- fakes ---------------------------------------------------------------------------------------

class FakeWhisper:
    """Mimics WhisperModel.transcribe: (lazy segments, info)."""

    def __init__(self, name, detect="en", probs=None, text="what's eating my disk", logprob=-0.3, no_speech=0.05):
        self.name, self.detect, self.probs = name, detect, probs
        self.text, self.logprob, self.no_speech, self.calls, self.kw = text, logprob, no_speech, [], []

    def transcribe(self, audio, language=None, **kw):
        self.calls.append(language)
        self.kw.append(kw)
        info = NS(language=self.detect, language_probability=0.9, all_language_probs=self.probs)
        seg = NS(text=" " + self.text, avg_logprob=self.logprob, no_speech_prob=self.no_speech)
        return iter([seg] if self.text else []), info


class FakeTranslator:
    def __init__(self):
        self.calls = []

    def translate(self, text, src, tgt):
        self.calls.append((src, tgt))
        if src == tgt:
            return text
        return {"నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది": "How is my computer doing?"}.get(text, f"[{tgt}] {text}")

    def release_idle(self, idle):
        pass


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def speak(self, text, lang):
        self.said.append((text, lang))

    def release_idle(self, idle):
        pass


class FakeStt:
    def __init__(self, result):
        self.result = result

    def transcribe(self, audio):
        return self.result

    def release_idle(self, idle):
        pass


class FakePlayer:
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


def transcript(text, lang="en", confident=True):
    from veda.voice.stt import Transcript

    return Transcript(text, lang, 0.9, -0.3, 0.05, "fake", confident, 1.0)


def tone(seconds=1.0, freq=440.0, amp=0.5):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


@pytest.fixture
def assistant(cfg, safety, tmp_path):
    temp = tmp_path / "Temp"
    make_file(temp / "a.tmp", 100, age_days=2)
    cfg["junk"]["temp_dirs"] = [temp]
    cfg["junk"]["downloads_dir"] = tmp_path / "none"
    cfg["scan"]["default_root"] = temp

    class NoLlm:
        def run(self, text):
            raise ConnectionError("down")

    return Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())


def make_pipeline(cfg, assistant, result, speaker=None, player=None, translator=None):
    return VoicePipeline(cfg, assistant, stt=FakeStt(result), translator=translator or FakeTranslator(),
                         speaker=speaker or FakeSpeaker(), player=player or FakePlayer(),
                         vad=lambda a: a, denoiser=lambda a: a)


# ---- F1: audio, denoise, vad ---------------------------------------------------------------------

def test_denoise_reduces_steady_noise_and_keeps_tone():
    rng = np.random.default_rng(0)
    clean = np.concatenate([np.zeros(SR, np.float32), tone(1.0), np.zeros(SR, np.float32)])
    noisy = clean + rng.normal(0, 0.05, clean.size).astype(np.float32)
    out = denoise(noisy)
    assert out.shape == noisy.shape and out.dtype == np.float32
    noise_before = np.mean(noisy[:SR] ** 2)
    noise_after = np.mean(out[:SR] ** 2)
    assert 10 * np.log10(noise_before / noise_after) > 6  # at least 6 dB quieter in the silent part
    assert np.mean(out[SR:2 * SR] ** 2) > 0.6 * np.mean(clean[SR:2 * SR] ** 2)  # tone mostly kept


def test_denoise_short_clip_is_returned_unchanged():
    short = np.ones(100, np.float32)
    assert np.array_equal(denoise(short), short)


def test_vad_returns_nothing_for_silence():
    assert speech_only(np.zeros(SR * 2, np.float32)).size == 0
    assert speech_only(np.zeros(0, np.float32)).size == 0


class FakeStream:
    def __init__(self, blocks):
        self.blocks = blocks

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        return np.full((n, 1), 0.1, np.float32), False


class FakeSd:
    def __init__(self):
        self.played, self.stopped, self.waited = [], 0, 0

    def InputStream(self, **kw):
        assert kw["samplerate"] == SR and kw["channels"] == 1
        return FakeStream(kw)

    def play(self, audio, rate):
        self.played.append((len(audio), rate))

    def stop(self):
        self.stopped += 1

    def wait(self):
        self.waited += 1


def test_recorder_records_while_key_held_and_respects_limit():
    held = iter([True, True, True, False])
    audio = Recorder(sd=FakeSd()).record(lambda: next(held), max_sec=10)
    assert audio.size == 3 * 800 and audio.dtype == np.float32
    capped = Recorder(sd=FakeSd()).record(lambda: True, max_sec=0.1)
    assert capped.size == 1600


def test_player_plays_queue_in_order_and_waits():
    sd = FakeSd()
    p = Player(sd=sd)
    p.play(np.zeros(10), 22050)
    p.play(np.zeros(20), 22050)
    p.wait(timeout=5)
    assert sd.played == [(10, 22050), (20, 22050)] and sd.waited == 2


def test_player_stop_clears_queue():
    import threading

    gate = threading.Event()

    class SlowSd(FakeSd):
        def wait(self):
            gate.wait(5)  # first clip "plays" until released

    sd = SlowSd()
    p = Player(sd=sd)
    for n in (1, 2, 3):
        p.play(np.zeros(n), 16000)
    for _ in range(100):  # let the worker pick up the first clip
        if sd.played:
            break
        threading.Event().wait(0.01)
    p.stop()
    gate.set()
    p.wait(timeout=5)
    assert sd.played == [(1, 16000)] and sd.stopped == 1


def test_player_survives_missing_audio_device():
    class BrokenSd(FakeSd):
        def play(self, audio, rate):
            raise OSError("no output device")

        def stop(self):
            raise OSError("no output device")

    p = Player(sd=BrokenSd())
    p.play(np.zeros(5), 16000)
    p.wait(timeout=5)
    p.stop()


def test_reply_is_one_smooth_clip_and_llm_questions_get_a_heads_up(cfg, assistant, monkeypatch):
    from veda.tools import health

    monkeypatch.setattr(health, "snapshot", lambda: {"cpu_percent": 21, "ram": {"percent": 63}, "disks": [
        {"mount": "C:\\", "percent": 98}, {"mount": "D:\\", "percent": 50}], "battery": {"percent": 100,
        "plugged": True}, "uptime_sec": 60})
    spk = FakeSpeaker()
    turn = make_pipeline(cfg, assistant, transcript("system health", "te"), speaker=spk).process(
        np.zeros(SR), Session())
    assert len(spk.said) == 1 and spk.said[0] == (turn.spoken, "te")  # one clip, no gaps
    assert 0 <= turn.timings["first_audio"] <= turn.timings["total"]
    assert "speaking after" in format_turn(turn)
    spk2 = FakeSpeaker()
    make_pipeline(cfg, assistant, transcript("write me a poem"), speaker=spk2).process(np.zeros(SR), Session())
    assert spk2.said[0] == ("One moment, sir.", "en")  # heads-up before the slow LLM
def test_lazy_loads_once_and_unloads_when_idle():
    now, loads = [0.0], []
    lazy = Lazy("m", lambda: loads.append(1) or "model", clock=lambda: now[0])
    assert not lazy.loaded and lazy.get() == "model" and lazy.get() == "model" and len(loads) == 1
    now[0] = 100
    assert not lazy.release_if_idle(300) and lazy.loaded
    now[0] = 500
    assert lazy.release_if_idle(300) and not lazy.loaded


# ---- F2: speech to text --------------------------------------------------------------------------

def stt_with(cfg, base, extra=None):
    models = {"whisper/base": base, **(extra or {})}
    return SpeechToText(cfg, factory=lambda path: next(
        m for k, m in models.items() if path.replace("\\", "/").endswith(k)))


def test_english_is_transcribed_by_base(cfg):
    base = FakeWhisper("base", probs=[("en", 0.95), ("te", 0.01)])
    tr = stt_with(cfg, base).transcribe(np.zeros(SR))
    assert tr.text == "what's eating my disk" and tr.language == "en" and tr.confident
    assert base.calls == [None] and tr.model == "whisper/base"


def test_telugu_goes_to_telugu_model(cfg):
    base = FakeWhisper("base", detect="ta", probs=[("ta", 0.5), ("te", 0.4)], text="wrong script")
    telugu = FakeWhisper("te", text="నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది")
    tr = stt_with(cfg, base, {"whisper/telugu-small-ct2": telugu}).transcribe(np.zeros(SR))
    assert tr.language == "te" and tr.text.startswith("నా") and telugu.calls == ["te"]


def test_allowed_language_without_own_model_reruns_base(cfg):
    cfg["voice"]["stt"]["models"] = {}
    base = FakeWhisper("base", detect="ur", probs=[("ur", 0.6), ("hi", 0.3)], text="kya haal hai")
    tr = stt_with(cfg, base).transcribe(np.zeros(SR))
    assert tr.language == "hi" and base.calls == [None, "hi"]


def test_forced_language_skips_detection(cfg):
    cfg["voice"]["language"] = "te"
    base = FakeWhisper("base")
    telugu = FakeWhisper("te", text="నా కంప్యూటర్")
    tr = stt_with(cfg, base, {"whisper/telugu-small-ct2": telugu}).transcribe(np.zeros(SR))
    assert tr.language == "te" and base.calls == [] and telugu.calls == ["te"]
    cfg["voice"]["language"] = "en"
    base2 = FakeWhisper("base")
    assert stt_with(cfg, base2).transcribe(np.zeros(SR)).language == "en" and base2.calls == ["en"]
    cfg["voice"]["language"] = "klingon"  # unknown -> auto
    base3 = FakeWhisper("base", probs=[("en", 0.9)])
    stt_with(cfg, base3).transcribe(np.zeros(SR))
    assert base3.calls == [None]


def test_low_confidence_and_empty_are_flagged(cfg):
    assert not stt_with(cfg, FakeWhisper("b", logprob=-2.0)).transcribe(np.zeros(SR)).confident
    assert not stt_with(cfg, FakeWhisper("b", no_speech=0.9)).transcribe(np.zeros(SR)).confident
    assert not stt_with(cfg, FakeWhisper("b", text="")).transcribe(np.zeros(SR)).confident


def test_pick_language_without_probabilities():
    info = NS(language="en", language_probability=0.8, all_language_probs=None)
    assert pick_language(info, ["en", "te"]) == ("en", 0.8)


def test_stt_release_idle_unloads(cfg):
    clock = [0.0]
    stt = SpeechToText(cfg, factory=lambda p: FakeWhisper(p), clock=lambda: clock[0])
    stt.transcribe(np.zeros(SR))
    clock[0] = 1000
    stt.release_idle(300)
    assert not stt.base.loaded


# ---- F3: translation and speech ------------------------------------------------------------------

class FakeSp:
    def encode(self, text, out_type=str):
        return text.split()

    def decode(self, tokens):
        return " ".join(tokens)


class FakeCt2:
    def __init__(self):
        self.batches = []

    def translate_batch(self, batch, target_prefix, **kw):
        self.batches.append((batch, target_prefix))
        pairs = zip(batch, target_prefix, strict=True)
        return [NS(hypotheses=[[prefix[0], *reversed(src[1:-1])]]) for src, prefix in pairs]


def test_translator_uses_nllb_codes_and_keeps_lines(cfg):
    ct2 = FakeCt2()
    tr = Translator(cfg, factory=lambda path: (ct2, FakeSp()))
    out = tr.translate("a b\n\nc d", "en", "te")
    assert out == "b a\n\nd c"
    batch, prefix = ct2.batches[0]
    assert batch[0][0] == "eng_Latn" and batch[0][-1] == "</s>" and prefix[0] == ["tel_Telu"]
    assert tr.translate("same", "te", "te") == "same" and len(ct2.batches) == 1
    tr.release_idle(0)
    assert not tr.model.loaded


def test_detect_script():
    assert detect_script("నా కంప్యూటర్") == "te"
    assert detect_script("मेरा कंप्यूटर") == "hi"
    assert detect_script("clean junk") == "en"


class FakeVoice:
    def synthesize(self, text, syn_config=None):
        self.syn_config = syn_config
        return iter([NS(audio_int16_array=np.ones(5, np.int16), sample_rate=22050),
                     NS(audio_int16_array=np.ones(3, np.int16), sample_rate=22050)])


def test_speaker_synthesizes_and_plays_with_language_fallback(cfg):
    sd = FakeSd()
    loaded = []
    sp = Speaker(cfg, Player(sd=sd), loader=lambda p: loaded.append(p.name) or FakeVoice())
    audio, rate = sp.synthesize("hello", "xx")  # unknown language -> English voice
    pause = int(22050 * 0.25)  # silence between sentences
    padding = int(22050 * 0.12) + int(22050 * 0.2)  # silent lead-in and tail (Bluetooth earbuds wake up late)
    assert audio.size == 8 + pause + padding and rate == 22050 and loaded == ["en_GB-alan-medium.onnx"]
    assert audio[: int(22050 * 0.12)].max() == 0 and audio[-int(22050 * 0.2):].max() == 0
    sp.speak("CPU 12%", "te")
    assert sd.played == [(8 + int(22050 * 0.25) + padding, 22050)] and loaded[-1] == "te_IN-maya-medium.onnx"
    sp.speak("   ", "en")
    assert len(sd.played) == 1


def test_speakable_and_spoken_summary():
    assert speakable("Dry run: 3 files, 1.5 GB -> Recycle Bin. CPU 12%") == \
        "Dry run: 3 files, 1.5 gigabytes to Recycle Bin. CPU 12 percent"
    assert spoken_summary("One line.", 160) == "One line."
    assert spoken_summary("Header\n  1. item", 160) == "Header. The details are on screen."
    # whole sentences only: never cut in the middle of one
    text = "First sentence here. Second sentence follows. Third one is longer than the limit allows."
    assert spoken_summary(text, 40) == "First sentence here. The details are on screen."
    assert spoken_summary(text, 60) == "First sentence here. Second sentence follows. The details are on screen."
    one_long = spoken_summary("word " * 60 + "end.", 40)  # a single long sentence is still spoken whole
    assert one_long.startswith("word ") and one_long.endswith("end.") and "..." not in one_long
    assert spoken_summary("", 10) == ""


# ---- F4: pipeline --------------------------------------------------------------------------------

def test_english_turn_reaches_assistant_and_is_spoken(cfg, assistant):
    spk = FakeSpeaker()
    p = make_pipeline(cfg, assistant, transcript("clean junk"), speaker=spk)
    turn = p.process(np.zeros(SR), Session())
    assert turn.reply.startswith("Dry run: 1 files") and turn.proposal
    assert spk.said[0][1] == "en" and spk.said[0][0].startswith("Right away, sir. Dry run")
    assert "you (en)> clean junk" in format_turn(turn) and turn.timings["total"] >= 0


def test_telugu_turn_translates_both_ways(cfg, assistant, monkeypatch):
    from veda.tools import health

    monkeypatch.setattr(health, "snapshot", lambda: {"cpu_percent": 12, "ram": {"percent": 77}, "disks": [],
                                                     "battery": None, "uptime_sec": 60})
    spk, tr = FakeSpeaker(), FakeTranslator()
    p = make_pipeline(cfg, assistant, transcript("నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", "te"), speaker=spk, translator=tr)
    turn = p.process(np.zeros(SR), Session())
    assert turn.english == "How is my computer doing?" and turn.reply.startswith("CPU 12%")
    assert tr.calls == [("te", "en"), ("en", "te")]
    assert spk.said == [(turn.spoken, "te")] and turn.spoken.startswith("[te] CPU 12%")
    assert "(spoken, te)" in format_turn(turn)


def test_voice_approval_and_undo(cfg, assistant, tmp_path):
    s = Session()
    for text in ("clean junk", "yes, do it"):
        make_pipeline(cfg, assistant, transcript(text)).process(np.zeros(SR), s)
    assert not (tmp_path / "Temp" / "a.tmp").exists()
    turn = make_pipeline(cfg, assistant, transcript("undo that")).process(np.zeros(SR), s)
    assert "Restored 1" in turn.reply and (tmp_path / "Temp" / "a.tmp").exists()


def test_unclear_audio_asks_to_repeat_or_type(cfg, assistant):
    spk = FakeSpeaker()
    turn = make_pipeline(cfg, assistant, transcript("mumble", confident=False), speaker=spk).process(
        np.zeros(SR), Session())
    unclear = persona.line(cfg, "unclear")
    assert turn.unclear and turn.reply == unclear and spk.said == [(unclear, "en")]
    silent = VoicePipeline(cfg, assistant, stt=FakeStt(None), translator=FakeTranslator(), speaker=FakeSpeaker(),
                           player=FakePlayer(), vad=lambda a: np.zeros(0, np.float32), denoiser=lambda a: a)
    assert silent.process(np.zeros(SR), Session()).unclear


def test_stop_interrupts_speech(cfg, assistant):
    player, spk = FakePlayer(), FakeSpeaker()
    turn = make_pipeline(cfg, assistant, transcript("Stop!"), speaker=spk, player=player).process(
        np.zeros(SR), Session())
    assert turn.reply == "Okay." and player.stopped == 1 and spk.said == []


def test_typed_fallback_handles_telugu_script(cfg, assistant):
    tr = FakeTranslator()
    p = make_pipeline(cfg, assistant, transcript("x"), translator=tr)
    turn = p.respond_typed("నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", Session())
    assert turn.language == "te" and turn.english == "How is my computer doing?"
    assert p.respond_typed("help", Session()).language == "en"


def test_no_speak_option(cfg, assistant):
    cfg["voice"]["speak"] = False
    spk = FakeSpeaker()
    make_pipeline(cfg, assistant, transcript("help"), speaker=spk).process(np.zeros(SR), Session())
    assert spk.said == []


def test_push_to_talk_loop_with_typed_fallback(cfg, assistant):
    results = iter([transcript("mumble", confident=False), transcript("help")])

    class SeqStt(FakeStt):
        def transcribe(self, audio):
            return next(results)

    player = FakePlayer()
    p = VoicePipeline(cfg, assistant, stt=SeqStt(None), translator=FakeTranslator(), speaker=FakeSpeaker(),
                      player=player, vad=lambda a: a, denoiser=lambda a: a)
    # key states: idle, pressed (turn 1: held 2 blocks), idle, pressed (turn 2), idle
    keys = iter([False, True, True, True, False, False, True, True, False, False])
    ticks = iter(range(100))
    shown, typed = [], iter(["system health?"])

    class Rec:
        def record(self, keep_going, max_sec):
            while keep_going():
                pass
            return np.zeros(SR, np.float32)

    run_loop(p, Session(), Rec(), lambda hk: next(keys, False), "ctrl+space", shown.append,
             lambda prompt: next(typed, ""), should_stop=lambda: next(ticks) > 12, sleep=lambda s: None)
    out = "\n".join(shown)
    assert "Hold ctrl+space while speaking" in out and out.count("listening...") == 2
    assert persona.line(cfg, "unclear") in out and "you (en)> system health?" in out and "Try:" in out
    assert player.stopped == 2  # each key press interrupts speech


def test_cli_voice_file_and_loop(cfg, assistant, monkeypatch, capsys):
    from veda import main as main_mod

    p = make_pipeline(cfg, assistant, transcript("help"))
    p.player = Player(sd=FakeSd())
    monkeypatch.setattr("veda.voice.audio.load_audio", lambda path: np.zeros(SR, np.float32))
    assert main_mod.run_voice(cfg, "clip.wav", no_speak=False, pipeline=p) == 0
    assert "veda> Try:" in capsys.readouterr().out
    deps = {"recorder": None, "is_pressed": lambda hk: False, "read_typed": input,
            "should_stop": iter([False, True]).__next__, "sleep": lambda s: None}
    assert main_mod.run_voice(cfg, None, no_speak=True, pipeline=p, loop_deps=deps) == 0
    assert cfg["voice"]["speak"] is False and "Hold ctrl+space while speaking" in capsys.readouterr().out


def test_doctor_reports_voice_models(cfg, tmp_path):
    from veda.doctor import check_voice_models

    cfg["voice"]["models_dir"] = tmp_path / "empty-models"
    missing = check_voice_models(cfg)
    assert missing.status == "warn" and "whisper/base" in missing.detail
    for rel in missing.data["missing"]:
        make_file(tmp_path / "empty-models" / rel)
    assert check_voice_models(cfg).status == "ok"


# ---- quiet mics, tap-to-talk, mic test --------------------------------------------------------------

def test_auto_gain_boosts_quiet_audio_only():
    from veda.voice.pipeline import auto_gain

    quiet = tone(0.5, amp=0.02)
    boosted, gain = auto_gain(quiet)
    assert gain == pytest.approx(12.0) and np.abs(boosted).max() == pytest.approx(0.24, rel=0.01)
    loud, gain2 = auto_gain(tone(0.5, amp=0.8))
    assert gain2 == 1.0 and np.abs(loud).max() == pytest.approx(0.8, rel=0.01)
    assert auto_gain(np.zeros(100, np.float32))[1] == 1.0


def test_prepare_detects_speech_before_denoising(cfg, assistant):
    seen = []

    def vad(a):  # like the real VAD: silence -> no speech
        seen.append(float(np.abs(a).max()))
        return a[: len(a) // 2] if np.abs(a).max() > 0 else np.zeros(0, np.float32)

    p = VoicePipeline(cfg, assistant, stt=FakeStt(None), translator=FakeTranslator(), speaker=FakeSpeaker(),
                      player=FakePlayer(), vad=vad, denoiser=lambda a: a * 0)  # a denoiser that eats everything
    speech, stats = p.prepare(tone(1.0, amp=0.05))
    assert seen[0] == pytest.approx(0.6, rel=0.01)  # VAD ran on the boosted original
    assert speech.size == SR // 2  # the destructive denoise output was not used
    assert np.abs(speech).max() == pytest.approx(0.05, rel=0.02)  # Whisper gets the original level, not the boost
    assert stats["gain"] == 12.0 and stats["speech_seconds"] == 0.5 and stats["seconds"] == 1.0


class ScriptedStream:
    """Mic stream returning blocks with given RMS levels, then silence."""

    def __init__(self, levels):
        self.levels = list(levels)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        level = self.levels.pop(0) if self.levels else 0.001
        return np.full((n, 1), level, np.float32), False


class ScriptedSd(FakeSd):
    def __init__(self, levels):
        super().__init__()
        self.levels = levels

    def InputStream(self, **kw):
        return ScriptedStream(self.levels)


def test_tap_mode_stops_after_a_pause():
    # 0.3 s quiet (floor), 1 s speech, then quiet: stops ~1 s after speech ends
    levels = [0.001] * 6 + [0.05] * 20
    audio = Recorder(sd=ScriptedSd(levels)).record_utterance(lambda: False, max_sec=15)
    assert 2.2 <= audio.size / SR <= 2.5


def test_tap_mode_gives_up_when_nobody_speaks_and_honours_stop():
    audio = Recorder(sd=ScriptedSd([0.001] * 1000)).record_utterance(lambda: False, max_sec=15, wait_sec=2)
    assert audio.size / SR == pytest.approx(2.0, abs=0.06)
    calls = iter([False] * 10 + [True])
    stopped = Recorder(sd=ScriptedSd([0.05] * 1000)).record_utterance(lambda: next(calls), max_sec=15)
    assert stopped.size == 10 * 800


def test_loop_switches_to_tap_mode_on_a_short_press(cfg, assistant):
    class Rec:
        def __init__(self):
            self.utterances = 0

        def record(self, keep_going, max_sec):
            keep_going()
            return np.zeros(800, np.float32)  # 0.05 s: a tap

        def record_utterance(self, stop, max_sec):
            self.utterances += 1
            return np.zeros(SR, np.float32)

    rec, shown = Rec(), []
    p = make_pipeline(cfg, assistant, transcript("help"))
    keys = iter([True, False, False, False])
    ticks = iter(range(10))
    run_loop(p, Session(), rec, lambda hk: next(keys, False), "ctrl+space", shown.append, lambda pr: "",
             should_stop=lambda: next(ticks) > 2, sleep=lambda s: None)
    assert rec.utterances == 1 and any("tap mode" in s for s in shown) and any("Try:" in s for s in shown)


def test_mic_test_reports_level_speech_and_transcript(cfg, assistant, capsys):
    from veda.main import run_mic_test

    class Rec:
        def __init__(self, audio):
            self.audio = audio

        def record(self, keep_going, max_sec):
            return self.audio

    clock = iter(range(100)).__next__
    p = make_pipeline(cfg, assistant, transcript("how is my computer doing"))
    assert run_mic_test(cfg, pipeline=p, recorder=Rec(tone(1.0, amp=0.05)), clock=clock) == 0
    out = capsys.readouterr().out
    assert "boost x12.0" in out and "Heard (en, clear): how is my computer doing" in out
    assert run_mic_test(cfg, pipeline=p, recorder=Rec(np.zeros(SR, np.float32)), clock=clock) == 1
    assert "almost) silence" in capsys.readouterr().out
    silent_vad = VoicePipeline(cfg, assistant, stt=FakeStt(None), translator=FakeTranslator(), speaker=FakeSpeaker(),
                               player=FakePlayer(), vad=lambda a: np.zeros(0, np.float32), denoiser=lambda a: a)
    assert run_mic_test(cfg, pipeline=silent_vad, recorder=Rec(tone(1.0)), clock=clock) == 1
    assert "No speech detected" in capsys.readouterr().out


# ---- switching the speaking voice ------------------------------------------------------------------------------


def test_pick_voice_by_gender_name_and_cycle():
    from veda.voice.tts import pick_voice
    assert pick_voice("use a female voice", None) == "heart"
    assert pick_voice("use a female voice", "heart") == "bella"
    assert pick_voice("switch to a male voice", "adam") == "michael"
    assert pick_voice("use the lessac voice", None) == "lessac"
    assert pick_voice("change your voice", "heart") == "bella"
    assert pick_voice("use a female voice", None, available=["jenny", "alan"]) == "jenny"
    assert pick_voice("hello there", None) is None


def test_router_voice_phrases():
    from veda.agent.router import route
    for t in ("use a female voice", "change your voice", "what voices do you have", "speak like a woman"):
        assert route(t).name == "voice_switch"
    for t in ("make a note about the voice recorder", "set a reminder to call the man", "how is my voice"):
        assert (route(t).name if route(t) else None) != "voice_switch"


def _piper_only_models(tmp_path):
    from veda.voice.tts import VOICES
    models = tmp_path / "models"
    (models / "piper").mkdir(parents=True, exist_ok=True)
    for _n, (engine, ident, _g, _d) in VOICES.items():
        if engine == "piper":
            (models / "piper" / ident).write_bytes(b"x")
    return models


def test_speaker_switch_saves_and_restores(cfg, tmp_path):
    from veda import db
    from veda.voice.tts import VOICES, Speaker
    db.init_db(cfg["paths"]["db_file"])
    cfg["voice"]["models_dir"] = _piper_only_models(tmp_path)
    cfg["voice"]["voices"] = {"en": "piper/" + VOICES["alan"][1]}
    sp = Speaker(cfg, player=object(), loader=lambda p: p)
    assert sp.current == "alan" and sp.engine == "piper"
    text, data = sp.switch("use a female voice")
    assert data == {"voice": "jenny"} and "Jenny" in text
    assert Speaker(cfg, player=object(), loader=lambda p: p).current == "jenny"  # remembered
    assert "Amy" in sp.switch("what voices do you have")[0]
    assert "Heart" not in sp.switch("what voices do you have")[0]  # not installed, so not offered


class FakeKokoro:
    def __init__(self):
        self.calls = []

    def create(self, text, voice, speed, lang):
        import numpy as np
        self.calls.append((text, voice, lang))
        return np.full(2400, 0.1, dtype=np.float32), 24000


def _kokoro_speaker(cfg, tmp_path, player):
    from veda import db
    from veda.voice.tts import KOKORO_FILES, Speaker
    db.init_db(cfg["paths"]["db_file"])
    models = _piper_only_models(tmp_path)
    for f in KOKORO_FILES:
        (models / f).parent.mkdir(parents=True, exist_ok=True)
        (models / f).write_bytes(b"x")
    cfg["voice"]["models_dir"] = models
    fake = FakeKokoro()
    return Speaker(cfg, player=player, loader=lambda p: p, kokoro=lambda m, v: fake), fake


def test_the_natural_kokoro_voice_is_the_default_when_installed(cfg, tmp_path):
    sd = FakeSd()
    sp, fake = _kokoro_speaker(cfg, tmp_path, Player(sd=sd))
    assert sp.engine == "kokoro" and sp.current == "heart"
    sp.speak("Hello there. How are you?", "en")
    sp.wait()
    sp.player.wait(5)
    assert fake.calls == [("Hello there. How are you?", "af_heart", "en-us")] and len(sd.played) == 1
    assert sd.played[0][1] == 24000


def test_kokoro_speech_is_generated_in_order_and_cancel_drops_the_rest(cfg, tmp_path):
    sd = FakeSd()
    sp, fake = _kokoro_speaker(cfg, tmp_path, Player(sd=sd))
    for t in ("one.", "two.", "three."):
        sp.speak(t, "en")
    sp.wait()
    sp.player.wait(5)
    assert [c[0] for c in fake.calls] == ["one.", "two.", "three."]
    sp.cancel()
    sp.speak("four.", "en")  # a new sentence after the interrupt is still spoken
    sp.wait()
    assert fake.calls[-1][0] == "four."


def test_switching_between_kokoro_and_piper_voices(cfg, tmp_path):
    sp, fake = _kokoro_speaker(cfg, tmp_path, Player(sd=FakeSd()))
    assert sp.switch("use a male voice")[1] == {"voice": "adam"} and sp.kokoro_voice == "am_adam"
    assert sp.switch("use the emma voice")[1] == {"voice": "emma"} and sp.kokoro_voice == "bf_emma"
    assert sp.switch("use the ryan voice")[1] == {"voice": "ryan"} and sp.engine == "piper"


# ---- a light model for the wake check, the accurate one for what you ask ----------------------------------------


def stt_models(cfg, models):
    return SpeechToText(cfg, factory=lambda path: next(m for k, m in models.items() if path.replace("\\", "/").endswith(k)))  # noqa: E501


def test_wake_check_uses_the_light_model_and_commands_use_the_accurate_one(cfg):
    cfg["voice"]["stt"].update({"model": "whisper/small", "wake_model": "whisper/base"})
    cfg["voice"]["language"] = "en"
    light = FakeWhisper("base", text="Hey Veda open camera")
    accurate = FakeWhisper("small", text="Hey Veda, open the camera.")
    stt = stt_models(cfg, {"whisper/small": accurate, "whisper/base": light})
    assert stt.transcribe_as(np.zeros(SR), "en").text == "Hey Veda open camera" and light.calls == ["en"]
    assert accurate.calls == []  # the wake pass never touches the heavy model
    assert stt.transcribe(np.zeros(SR)).text == "Hey Veda, open the camera." and accurate.calls == ["en"]
    stt.release_idle(0)
    assert not stt.base.loaded and not stt.fast.loaded


def test_default_config_uses_one_model_for_everything(cfg):
    base = FakeWhisper("base")
    stt = stt_with(cfg, base)
    assert stt.fast is stt.base and stt.refine_command is False


def test_command_after_the_wake_word_is_heard_again_with_the_accurate_model(cfg):
    from veda.voice.wake import WakeDetector
    cfg["voice"]["stt"].update({"model": "whisper/small", "wake_model": "whisper/base", "refine_command": True})
    cfg["voice"]["language"] = "en"
    light = FakeWhisper("base", text="hey veda open camera recall myself")
    accurate = FakeWhisper("small", text="Hey Veda, open camera and record myself.")
    stt = stt_models(cfg, {"whisper/small": accurate, "whisper/base": light})
    wake = WakeDetector(stt, ["hey veda"]).detect(np.zeros(SR))
    assert wake.woken and wake.command == "open camera and record myself" and wake.heard.startswith("hey veda open")
    cfg["voice"]["stt"]["refine_command"] = False
    stt2 = stt_models(cfg, {"whisper/small": FakeWhisper("small", text="x"),
                            "whisper/base": FakeWhisper("base", text="hey veda open camera")})
    assert WakeDetector(stt2, ["hey veda"]).detect(np.zeros(SR)).command == "open camera"


def test_short_commands_get_a_wide_search_and_the_hint_but_long_speech_does_not(cfg):
    cfg["voice"]["language"] = "en"
    base = FakeWhisper("base")
    stt = stt_with(cfg, base)
    stt.transcribe(np.zeros(SR * 3))
    stt.transcribe(np.zeros(SR * 12))
    short, long_ = base.kw
    assert short["beam_size"] == 5 and short.get("initial_prompt")
    assert long_["beam_size"] == 1 and "initial_prompt" not in long_  # the hint makes Whisper repeat over long speech


def test_mic_level_is_optional_and_never_crashes():
    from veda.voice.mic import set_input_level

    assert set_input_level(None) is None
