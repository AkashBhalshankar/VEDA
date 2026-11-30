# covers: F2, F4, P1
"""Hands-free voice: wake phrase matching, segmenter, wake detector and the always-on conversation loop."""

import time

import numpy as np
import pytest

from tests.conftest import make_file
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.voice.pipeline import VoicePipeline
from veda.voice.stt import Transcript
from veda.voice.wake import Segmenter, Wake, WakeDetector, run_wake_loop, split_wake

PHRASES = ["hey veda", "rey veda", "hey", "rey"]
SR, BLOCK = 16000, 800


# ---- wake phrase matching (inputs are real Whisper outputs measured on this laptop) --------------------

@pytest.mark.parametrize("heard,rest", [
    ("Hey Vetta, what's eating my disk?", "what's eating my disk"),
    ("Hey, Fedder.", ""),
    ("Rae Veda, how was my computer doing?", "how was my computer doing"),
    ("Hey Vedas, how is my computer?", "how is my computer"),
    ("Yevida.", ""),
    ("Hey Veda", ""),
    ("Hey, how are you?", "how are you"),
    ("Rey clean junk", "clean junk"),
    ("రేయ్ వేదా, నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది?", "నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది"),
])
def test_wake_phrases_match_whisper_spellings(heard, rest):
    assert split_wake(heard, PHRASES) == (True, rest)


@pytest.mark.parametrize("heard", ["The weather is nice today.", "Please send me the report by evening.",
                                   "I am going to the office.", "He said it was fine", "Better luck next time", ""])
def test_ordinary_speech_does_not_wake(heard):
    assert split_wake(heard, PHRASES)[0] is False


def test_only_configured_phrases_wake():
    assert split_wake("Hey, how are you?", ["hey veda"]) == (False, "")  # plain "hey" not enabled
    assert split_wake("Hey Veda, clean junk", ["hey veda"]) == (True, "clean junk")
    assert split_wake("Veda, clean junk", ["veda"]) == (True, "clean junk")
    assert split_wake("Better clean junk", ["veda"])[0] is False  # common word, not the name


# ---- segmenter -----------------------------------------------------------------------------------------

def blocks(levels):
    return [np.full(BLOCK, lv, np.float32) for lv in levels]


def fake_silero(win):
    """Speech probability by loudness (the real Silero model is tested with real clips elsewhere)."""
    return np.array([0.9 if np.sqrt(np.mean(win**2)) > 0.04 else 0.05])


def test_segmenter_cuts_speech_with_preroll_and_ignores_clicks():
    seg = Segmenter(model=fake_silero)
    out = [seg.feed(b) for b in blocks([0.001] * 10 + [0.05] * 1 + [0.001] * 30)]  # 50 ms click: too short
    assert all(o is None for o in out)
    out = [seg.feed(b) for b in blocks([0.05] * 20 + [0.001] * 20)]
    segments = [o for o in out if o is not None]
    assert len(segments) == 1
    assert 1.6 <= segments[0].size / SR <= 2.5  # pre-roll + 1 s speech + 0.8 s tail


def test_segmenter_caps_long_speech_and_boosts_quiet_rooms():
    seg = Segmenter(model=fake_silero, max_sec=2.0)
    out = [seg.feed(b) for b in blocks([0.05] * 100)]
    assert sum(o is not None for o in out) >= 2
    quiet = Segmenter(model=fake_silero)
    for b in blocks([0.001] * 200):
        quiet.feed(b)
    assert quiet.gain == pytest.approx(10.0, rel=0.2)  # room noise 0.001 -> boost about 10x


def test_segmenter_with_real_silero_on_silence():
    seg = Segmenter()
    assert all(seg.feed(b) is None for b in blocks([0.0] * 40))


def test_chime_is_short_and_soft():
    from veda.voice.wake import chime

    c = chime()
    assert c.dtype == np.int16 and 0.1 < c.size / 22050 < 0.25 and np.abs(c).max() < 0.3 * 32767


# ---- wake detector -------------------------------------------------------------------------------------

def tr(text, lang="en", confident=True):
    return Transcript(text, lang, 0.9, -0.3, 0.05, "fake", confident, 0.1)


class Stt:
    """Scripted STT: transcribe_as (wake pass), detect_language, transcribe (full)."""

    def __init__(self, wake_texts=(), full=(), lang="en"):
        self.wake_texts, self.full, self.lang = list(wake_texts), list(full), lang
        self.calls = []

    def transcribe_as(self, audio, language):
        self.calls.append("as")
        return tr(self.wake_texts.pop(0) if self.wake_texts else "")

    def detect_language(self, audio):
        self.calls.append("detect")
        return self.lang

    def transcribe(self, audio):
        self.calls.append("full")
        return self.full.pop(0) if self.full else tr("")

    def release_idle(self, idle):
        pass


def test_detector_english_command_uses_fast_pass_only():
    stt = Stt(["Hey Veda, clean junk"])
    assert WakeDetector(stt, PHRASES).detect(np.zeros(SR)) == Wake(True, "clean junk", "en", "Hey Veda, clean junk")
    assert stt.calls == ["as", "detect"]


def test_detector_wake_only_and_no_wake():
    assert WakeDetector(Stt(["Hey Veda."]), PHRASES).detect(np.zeros(SR)) == Wake(True, heard="Hey Veda.")
    stt = Stt(["The weather is nice"])
    miss = WakeDetector(stt, PHRASES).detect(np.zeros(SR))
    assert miss.woken is False and miss.heard == "The weather is nice" and stt.calls == ["as"]


def test_detector_telugu_command_gets_native_transcript():
    stt = Stt(["Hey Vedas, how is my computer?"], [tr("రేయ్ వేదా, నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", "te")], lang="te")
    wake = WakeDetector(stt, PHRASES).detect(np.zeros(SR))
    assert (wake.woken, wake.command, wake.language) == (True, "నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", "te")
    stt2 = Stt(["Hey Veda, how is my computer?"], [tr("నా కంప్యూటర్ ఎలా ఉంది", "te")], lang="te")
    assert WakeDetector(stt2, PHRASES).detect(np.zeros(SR)).command == "నా కంప్యూటర్ ఎలా ఉంది"  # no native wake


# ---- the always-on loop --------------------------------------------------------------------------------

class Mic:
    def __init__(self, levels):
        self.blocks = blocks(levels)

    def read(self):
        return self.blocks.pop(0) if self.blocks else np.full(BLOCK, 0.001, np.float32)

    @property
    def done(self):
        return not self.blocks


class Speaker:
    def __init__(self):
        self.said = []

    def speak(self, text, lang):
        self.said.append((text, lang))

    def release_idle(self, idle):
        pass


class Player:
    def __init__(self, busy_reads=0):
        self.stopped, self.busy_reads, self.played = 0, busy_reads, 0

    def play(self, audio, rate):
        self.played += 1

    def stop(self):
        self.stopped += 1

    def busy(self):
        if self.busy_reads:
            self.busy_reads -= 1
            return True
        return False


class Tr:
    def translate(self, text, src, tgt):
        return {"నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది": "How is my computer doing?"}.get(text, text)

    def release_idle(self, idle):
        pass


@pytest.fixture
def assistant(cfg, safety, tmp_path, monkeypatch):
    from veda.tools import health

    temp = tmp_path / "Temp"
    make_file(temp / "a.tmp", 100, age_days=2)
    cfg["junk"]["temp_dirs"] = [temp]
    cfg["junk"]["downloads_dir"] = tmp_path / "none"
    cfg["user_name"] = "Akash"
    cfg["address"] = ""  # call the user by name
    monkeypatch.setattr(health, "snapshot", lambda: {"cpu_percent": 12, "ram": {"percent": 60}, "disks": [],
                                                     "battery": None, "uptime_sec": 60})

    class NoLlm:
        def run(self, text, history=None):
            raise ConnectionError("down")

    return Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())


SPEECH = [0.001] * 8 + [0.05] * 20 + [0.001] * 16  # quiet, 1 s of speech, pause


class TalkingSpeaker(Speaker):
    """Speaking takes a while: the player stays busy for `reads` microphone reads after each spoken reply."""

    def __init__(self, player, reads):
        super().__init__()
        self.player, self.reads = player, reads

    def speak(self, text, lang):
        super().speak(text, lang)
        self.player.busy_reads = self.reads

    def recent_spoken(self, window_sec=45.0):
        from veda.voice.tts import speakable
        return speakable(" ".join(t for t, _ in self.said))


def run(cfg, assistant, levels, stt, player=None, keys=None, follow_up=8, muted_until=0.0, pressed=None, barge=False,
        speaker=None, **loop):
    cfg["voice"]["wake"]["follow_up_sec"] = follow_up
    cfg["voice"]["barge_in"] = barge
    if barge:
        loop["barge_segmenter"] = Segmenter(model=fake_silero)
    player = player or Player()
    speaker = speaker or Speaker()
    p = VoicePipeline(cfg, assistant, stt=stt, translator=Tr(), speaker=speaker, player=player,
                      vad=lambda a: a, denoiser=lambda a: a)
    mic, shown, states, turns, heard = Mic(levels), [], [], [], []
    t = [0.0]

    def clock():
        return t[0]

    def read():
        t[0] += 0.05
        if barge:
            time.sleep(0.002)  # a real microphone delivers a block every 50 ms; the listener thread must not race ahead
        return mic.read()

    mic_wrap = type("M", (), {"read": staticmethod(read)})()
    key_seq = iter(keys or [])
    stop_after = [0]

    def should_stop():
        if mic.done:
            stop_after[0] += 1
        return stop_after[0] > 5

    run_wake_loop(p, Session(), mic_wrap, pressed or (lambda hk: next(key_seq, False)), "ctrl+space", shown.append,
                  should_stop=should_stop, on_state=states.append, on_turn=turns.append, clock=clock,
                  on_heard=lambda text, woke: heard.append((text, woke)),
                  segmenter=Segmenter(model=fake_silero), is_muted=lambda: t[0] < muted_until, **loop)
    return {"turns": turns, "said": speaker.said, "states": states, "shown": shown, "player": player,
            "heard": heard}


def test_wake_with_command_answers_and_keeps_listening(cfg, assistant):
    stt = Stt(["Hey Veda, system health"], [tr("thanks")])
    r = run(cfg, assistant, SPEECH + SPEECH, stt)  # second utterance inside the follow-up window: no wake needed
    assert r["turns"][0].reply.startswith("CPU 12%") and len(r["turns"]) == 2
    assert r["turns"][1].english == "thanks"  # answered without saying the wake phrase again
    assert r["said"][0][0].startswith("CPU 12 percent") is False and r["said"][0][1] == "en"
    assert "Listening for 'Hey Veda'" in r["shown"][0]
    assert {"idle", "listening", "thinking"} <= set(r["states"])


def test_wake_only_says_yes_then_takes_the_command(cfg, assistant):
    stt = Stt(["Rae Veda."], [tr("clean junk")])
    r = run(cfg, assistant, SPEECH + SPEECH, stt)
    assert r["turns"][0].reply == "Yes, Akash?" and r["said"][0] == ("Yes, Akash?", "en")
    assert r["player"].played >= 1  # chime the moment the wake phrase was heard
    assert r["turns"][1].reply.startswith("Dry run: 1 files")


def test_other_people_talking_is_ignored_but_shown_on_the_hud(cfg, assistant):
    stt = Stt(["The weather is nice today."])
    r = run(cfg, assistant, SPEECH, stt)
    assert r["turns"] == [] and r["said"] == [] and stt.calls == ["as"]
    assert r["heard"] == [("The weather is nice today.", False)]  # never silently ignored: the HUD shows it


def test_heard_feedback_when_woken(cfg, assistant):
    r = run(cfg, assistant, SPEECH, Stt(["Hey Veda, system health"]))
    assert r["heard"] == [("Hey Veda, system health", True)]


def test_keep_listening_mode_needs_no_wake_word_until_go_to_sleep(cfg, assistant):
    stt = Stt(["Hey Veda, keep listening", "Never reached"], [tr("system health"), tr("thanks"), tr("go to sleep")])
    r = run(cfg, assistant, SPEECH * 4, stt, follow_up=1)  # window is only 1 s: only keep-listening can explain this
    replies = [t.english for t in r["turns"]]
    assert replies[0] == "keep listening" and "I'm listening" in r["turns"][0].reply
    assert replies[1:3] == ["system health", "thanks"]  # no wake phrase, window long expired
    assert r["turns"][3].reply == "Very good, Akash. I'll be here when you need me." and stt.calls.count("as") == 1


def test_follow_up_window_defaults_to_30_seconds(cfg):
    assert cfg["voice"]["wake"]["follow_up_sec"] == 30 and cfg["voice"]["wake"]["always"] is False


def test_follow_up_window_expires(cfg, assistant):
    stt = Stt(["Hey Veda, thanks", "I am talking to someone else"])
    r = run(cfg, assistant, SPEECH + [0.001] * 60 + SPEECH, stt, follow_up=1)  # 3 s gap > 1 s window
    assert len(r["turns"]) == 1 and stt.calls.count("as") == 2


def test_bye_closes_the_conversation(cfg, assistant):
    stt = Stt(["Hey Veda, bye", "The weather is nice"])
    r = run(cfg, assistant, SPEECH + SPEECH, stt)
    assert r["turns"][0].reply == "Very good, Akash. I'll be here when you need me."
    assert len(r["turns"]) == 1 and stt.calls.count("as") == 2  # next speech needed the wake phrase again


def test_telugu_wake_command_answers_in_telugu(cfg, assistant):
    stt = Stt(["Hey Vedas, how is my computer?"], [tr("రేయ్ వేదా, నా కంప్యూటర్ ఆరోగ్యం ఎలా ఉంది", "te")], lang="te")
    r = run(cfg, assistant, SPEECH, stt)
    turn = r["turns"][0]
    assert turn.language == "te" and turn.english == "How is my computer doing?" and turn.reply.startswith("CPU 12%")
    assert r["said"][0][1] == "te"


def test_vedas_own_voice_is_not_heard(cfg, assistant):
    stt = Stt(["Hey Veda, system health"])
    r = run(cfg, assistant, SPEECH, stt, player=Player(busy_reads=1000))
    assert r["turns"] == [] and stt.calls == [] and "speaking" in r["states"]


def test_hotkey_hold_and_tap(cfg, assistant):
    # hold for 1 s (20 blocks) -> one push-to-talk turn
    stt = Stt([], [tr("system health")])
    r = run(cfg, assistant, [0.05] * 30, stt, keys=[True] * 20)
    assert len(r["turns"]) == 1 and r["player"].stopped == 1 and r["turns"][0].reply.startswith("CPU 12%")
    # tap (1 block) opens the window: the next utterance needs no wake phrase
    stt2 = Stt([], [tr("system health")])
    r2 = run(cfg, assistant, [0.001] * 4 + SPEECH, stt2, keys=[False, True])
    assert len(r2["turns"]) == 1 and "as" not in stt2.calls


# ---- small talk and memory -----------------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [("hi", "greeting"), ("Hello Veda!", "greeting"), ("how are you?", "how_are_you"),
                                       ("what's up", "how_are_you"), ("who are you", "who"), ("thank you", "thanks"),
                                       ("bye", "bye"), ("I'm so tired", "feeling")])
def test_smalltalk_is_instant_and_friendly(assistant, text, kind):
    reply = assistant.handle(text, Session())
    assert reply.intent == "smalltalk" and reply.data == {"kind": kind}
    if kind in ("greeting", "thanks"):
        assert "Akash" in reply.text or reply.text == "Happy to be of service."


def test_smalltalk_does_not_swallow_commands(assistant):
    from veda.agent.router import route

    assert route("what's up with my disk usage").name == "disk_usage"
    assert route("hi, what's eating my disk?").name == "disk_usage"
    assert route("thanks, clean junk").name == "clean_junk"


def test_llm_gets_recent_history(cfg, safety):
    seen = {}

    class Llm:
        def run(self, text, history=None):
            seen["history"] = list(history or [])
            return "Sure."

    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=Llm())
    s = Session()
    a.handle("hi", s)
    a.handle("tell me something nice", s)
    assert seen["history"][0][0] == "hi"


def test_muted_microphone_hears_nothing(cfg, assistant):
    stt = Stt(["Hey Veda, system health"] * 2, [])
    r = run(cfg, assistant, SPEECH + SPEECH, stt, muted_until=1e9)
    assert r["turns"] == [] and r["heard"] == [] and r["said"] == [] and stt.calls == []
    assert set(r["states"]) == {"muted"}


def test_unmuting_resumes_listening_and_forgets_the_open_conversation(cfg, assistant):
    stt = Stt(["Hey Veda, system health"], [])
    muted_seconds = len(SPEECH) * 0.05 + 0.1  # the whole first utterance is spoken while muted
    r = run(cfg, assistant, SPEECH + SPEECH, stt, muted_until=muted_seconds)
    assert len(r["turns"]) == 1 and r["heard"] == [("Hey Veda, system health", True)]  # only the second was heard
    assert r["states"][0] == "muted" and "idle" in r["states"]


def test_mute_hotkey_toggles_once_per_press_and_silences_speech(cfg, assistant):
    toggles, player = [], Player()
    held = {"n": 0}

    def pressed(key):
        if key == "ctrl+alt+m":
            held["n"] += 1
            return 3 <= held["n"] <= 6  # one long press = one toggle
        return False

    stt = Stt([], [])
    run(cfg, assistant, SPEECH, stt, player=player, pressed=pressed, mute_hotkey="ctrl+alt+m",
        toggle_mute=lambda: toggles.append(1))
    assert toggles == [1]


def test_saying_mute_yourself_mutes_after_the_reply_is_spoken(cfg, assistant):
    muted, toggles = [False], []

    def toggle():
        toggles.append(1)
        muted[0] = not muted[0]

    stt = Stt(["Hey Veda, mute yourself"], [])
    cfg["voice"]["barge_in"] = False
    player = Player(busy_reads=6)  # the confirmation is still playing for a few reads
    cfg["voice"]["wake"]["follow_up_sec"] = 8
    speaker = Speaker()
    p = VoicePipeline(cfg, assistant, stt=stt, translator=Tr(), speaker=speaker, player=player,
                      vad=lambda a: a, denoiser=lambda a: a)
    mic, t, states = Mic(SPEECH + [0.001] * 60), [0.0], []

    def read():
        t[0] += 0.05
        return mic.read()

    run_wake_loop(p, Session(), type("M", (), {"read": staticmethod(read)})(), lambda hk: False, "ctrl+space",
                  lambda text: None, should_stop=lambda: mic.done, on_state=states.append, clock=lambda: t[0],
                  segmenter=Segmenter(model=fake_silero), is_muted=lambda: muted[0], toggle_mute=toggle)
    assert toggles == [1] and states[-1] == "muted"
    assert "muting" in speaker.said[-1][0].lower()  # the confirmation was spoken in full


# ---- barge-in: talk over VEDA and it stops and listens ---------------------------------------------------------

def test_decide_ignores_echo_and_acts_on_new_words():
    from veda.voice.barge import decide

    def wake(t):
        return split_wake(t, PHRASES)

    spoken = "Your plan starts on December first. Day one is ready with five tasks left."
    assert decide("Day one is ready with five tasks", spoken, wake) is None  # that is VEDA's own voice coming back
    assert decide("", spoken, wake) is None and decide("hmm", spoken, wake) is None
    assert decide("what is the weather in Pune", spoken, wake) == ("command", "what is the weather in Pune")
    assert decide("stop", spoken, wake) == ("stop", "")
    assert decide("wait, open the camera", spoken, wake) == ("stop", "open the camera")
    assert decide("Hey Veda, volume up", spoken, wake) == ("command", "volume up")
    assert decide("Hey Veda", spoken, wake) == ("stop", "")


def test_detector_throttles_speech_to_text_while_speaking():
    from veda.voice.barge import BargeDetector

    stt = Stt(["what is the time", "what is the date"])
    t = [100.0]
    det = BargeDetector(Segmenter(model=fake_silero), stt, lambda: "something else entirely",
                        lambda x: split_wake(x, PHRASES), lambda a: (a, {}), lambda: t[0], min_words=2, cooldown_sec=1.2)
    out = [det.feed(b) for b in blocks([0.05] * 20 + [0.001] * 20)]
    assert [o for o in out if o] == [("command", "what is the time")]
    t[0] += 0.5  # a second utterance only 0.5 s later: skipped, no speech-to-text spent on it
    out = [det.feed(b) for b in blocks([0.05] * 20 + [0.001] * 20)]
    assert [o for o in out if o] == [] and stt.calls == ["as"]


def test_talking_over_a_spoken_answer_stops_it_and_answers_the_new_question(cfg, assistant):
    # "system health" is being spoken (the player stays busy for a while); you cut in with a new question
    stt = Stt(["Hey Veda, system health", "wait, what about the junk files"], [])
    player = Player()
    r = run(cfg, assistant, SPEECH + [0.001] * 40 + SPEECH + [0.001] * 20, stt, player=player, barge=True,
            speaker=TalkingSpeaker(player, 400))
    assert player.stopped >= 1  # VEDA was cut off
    english = [t.english for t in r["turns"]]
    assert english[0] == "system health" and any("junk" in e for e in english[1:])


def test_echo_of_its_own_voice_does_not_interrupt(cfg, assistant):
    stt = Stt(["Hey Veda, system health", "CPU twelve percent, RAM sixty percent"], [])
    player = Player()
    r = run(cfg, assistant, SPEECH + [0.001] * 40 + SPEECH + [0.001] * 20, stt, player=player, barge=True,
            speaker=TalkingSpeaker(player, 400))
    assert player.stopped == 0 and len(r["turns"]) == 1


def test_barge_in_can_be_switched_off(cfg, assistant):
    stt = Stt(["Hey Veda, system health", "what about the junk files"], [])
    player = Player()
    r = run(cfg, assistant, SPEECH + [0.001] * 40 + SPEECH + [0.001] * 20, stt, player=player, barge=False,
            speaker=TalkingSpeaker(player, 400))
    assert player.stopped == 0 and len(r["turns"]) == 1
