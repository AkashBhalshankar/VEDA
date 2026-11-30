"""Desktop control: sentences map to fixed actions; buttons are found by name (fakes, no real UI)."""

import pytest

from veda.agent.router import route
from veda.tools.desktop import Desktop, classify, match_button, run


class Btn:
    def __init__(self, name):
        self.Name = name


class FakeUi:
    """A Camera window whose buttons change as you press them, like the real app."""

    def __init__(self, names, present=True):
        self.names, self.present, self.pressed = list(names), present, []

    def window(self, title=None):
        return object() if self.present else None

    def buttons(self, win):
        return [Btn(n) for n in self.names]

    def press(self, b):
        self.pressed.append(b.Name)


def desk(names, present=True):
    ui = FakeUi(names, present)
    launched, keys = [], []
    d = Desktop(ui=ui, keys=lambda *c: keys.append(c), typer=lambda t: keys.append(t), launcher=launched.append,
                sleep=lambda s: None)
    return d, ui, launched, keys


@pytest.mark.parametrize("text,expected", [
    ("open camera and record my video", ("camera", "record")),
    ("Are you able to open camera and record my video?", ("camera", "record")),
    ("start recording", ("camera", "record")),
    ("pause the recording", ("camera", "pause")),
    ("resume the video", ("camera", "resume")),
    ("stop recording", ("camera", "stop")),
    ("take a photo", ("camera", "photo")),
    ("volume up", ("shortcut", "vol_up")),
    ("make it louder", ("shortcut", "vol_up")),
    ("turn the volume down", ("shortcut", "vol_down")),
    ("next song", ("shortcut", "next")),
    ("pause the music", ("shortcut", "play_pause")),
    ("minimize this", ("shortcut", "minimize")),
    ("take a screenshot", ("shortcut", "screenshot")),
    ("record my screen", ("shortcut", "screen_record")),
    ("click save", ("click", "save")),
    ("type hello world", ("type", "hello world")),
    ("close this window", ("close", "")),
])
def test_classify(text, expected):
    assert classify(text) == expected


@pytest.mark.parametrize("text", ["what's the weather", "open notepad", "what is eating my disk", "remind me to call",
                                  "start focus timer", "tell me a joke"])
def test_not_desktop(text):
    assert classify(text) is None


def test_router_sends_desktop_phrases():
    assert route("stop recording").name == "macro_stop"  # the assistant hands it to the camera unless a routine is being taught
    assert route("pause the recording").name == "desktop"
    assert route("open camera and take a photo").name == "desktop"
    assert route("open camera").name == "open_app"
    assert route("start focus timer").name == "focus_timer"


def test_match_button_prefers_exact():
    assert match_button([Btn("Take video"), Btn("Take video settings")], ["Take video"]).Name == "Take video"
    assert match_button([Btn("Pause video recording")], ["Pause"]).Name == "Pause video recording"
    assert match_button([Btn("Zoom")], ["Pause"]) is None


def test_record_opens_camera_if_closed_then_presses_take_video():
    d, ui, launched, _ = desk(["Take video", "Switch to photo mode"], present=False)
    ui_calls = iter([False, True])
    ui.window = lambda title=None: object() if next(ui_calls, True) else None
    text, data = d.camera("record")
    assert launched == ["microsoft.windows.camera:"] and ui.pressed == ["Take video"] and "started" in text


def test_pause_resume_stop_press_the_right_buttons():
    d, ui, *_ = desk(["Pause video recording", "Stop taking video"])
    d.camera("pause")
    d.camera("stop")
    assert ui.pressed == ["Pause video recording", "Stop taking video"]


def test_stop_without_camera_says_so():
    d, ui, launched, _ = desk([], present=False)
    text, _ = d.camera("stop")
    assert "isn't open" in text and not launched


def test_photo_mode_switch_first_when_needed():
    d, ui, *_ = desk(["Switch to photo mode", "Take video"])
    ui.names = ["Switch to photo mode", "Take video"]
    d.camera("record")
    assert ui.pressed == ["Take video"]


def test_shortcuts_send_keys():
    d, _, _, keys = desk([])
    d.shortcut("vol_up")
    d.shortcut("screenshot")
    flat = [chord for call in keys for chord in call]
    assert flat.count(("vol_up",)) == 5 and ("win", "prtsc") in flat


def test_run_reports_failure_without_crashing():
    class Boom(Desktop):
        def camera(self, action):
            raise OSError("no camera service")
    text, data = run("start recording", Boom(ui=FakeUi([]), keys=lambda *c: None, launcher=lambda t: None))
    assert "couldn't do that" in text and data["ok"] is False
