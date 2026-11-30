"""Desktop control: sentences map to fixed actions; buttons are found by name (fakes, no real UI)."""

import pytest

from veda.agent.router import route
from veda.tools.apps import find_start_app, open_installed
from veda.tools.desktop import Desktop, classify, match_button, parse_write, paste_text, run
from veda.tools.desktop import run as desktop_run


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
    assert route("stop recording").name == "macro_stop"  # the assistant hands it to the camera unless a routine is being taught  # noqa: E501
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


# ---- writing in Notepad -----------------------------------------------------------------------------------------



@pytest.mark.parametrize("text,compose,what", [
    ("write hello world in notepad", False, "hello world"),
    ("open notepad and write my name is Akash", False, "my name is Akash"),
    ("type buy milk in notepad", False, "buy milk"),
    ("jot down call mom in notepad", False, "call mom"),
    ("write 'good morning team' in notepad", False, "good morning team"),
    ("write a letter to my manager about leave in notepad", True, "a letter to my manager about leave"),
    ("draft an email to the bank in notepad", True, "an email to the bank"),
])
def test_parse_write(text, compose, what):
    job = parse_write(text)
    assert job["compose"] is compose and job["what"] == what


def test_not_about_notepad_is_not_a_write():
    assert parse_write("write a poem about rain") is None
    assert parse_write("open notepad") is None


class Win:
    def __init__(self, handle, name):
        self.NativeWindowHandle, self.Name = handle, name


class NotepadUi(FakeUi):
    """Two Notepad windows already hold your text; launching Notepad adds a third, empty one."""

    def __init__(self):
        super().__init__([])
        self.mine = [Win(1, "*VLLM's - Notepad"), Win(2, "Untitled - Notepad")]
        self.launched = False
        self.focused = []
        self.typed_into = None

    def windows(self, title):
        return self.mine + ([Win(99, "Untitled - Notepad")] if self.launched else [])

    def activate(self, win):
        self.focused.append(win.NativeWindowHandle)

    def text_of(self, win):
        return self.pasted if win.NativeWindowHandle == 99 else "your own text"


def test_writes_only_in_a_brand_new_notepad_window():
    ui, keys = NotepadUi(), []
    clip = {"v": "my clipboard"}

    def put(t):
        clip["v"] = t
        return True

    d = Desktop(ui=ui, keys=lambda *c: keys.append(c) or setattr(ui, "pasted", clip["v"]), launcher=lambda p: setattr(ui, "launched", True),  # noqa: E501
                sleep=lambda s: None)
    import veda.tools.desktop as mod
    orig = mod.paste_text
    mod.paste_text = lambda text, keys=None, **k: orig(text, keys=keys, get=lambda: clip["v"], put=put, pause=0)
    try:
        text, data = d.write_in("notepad", "Notepad", "notepad.exe", "Dear team, I am on leave tomorrow.", "Notepad")
    finally:
        mod.paste_text = orig
    assert text == "Done, I wrote it in Notepad." and data["chars"] == 34
    assert ui.focused == [99]  # only the new window was used; your two existing Notepads were never touched
    assert (("ctrl", "v"),) in keys and clip["v"] == "my clipboard"  # pasted, then your clipboard was given back


def test_no_new_window_means_nothing_is_written():
    ui = NotepadUi()
    d = Desktop(ui=ui, keys=lambda *c: None, launcher=lambda p: None, sleep=lambda s: None)  # the launch never opens a window  # noqa: E501
    text, data = d.write_in("notepad", "Notepad", "notepad.exe", "hello", "Notepad")
    assert "wrote nothing" in text and ui.focused == []


def test_paste_text_restores_the_clipboard_even_if_pasting_fails():
    clip = {"v": "old"}
    with pytest.raises(RuntimeError):
        paste_text("new", keys=lambda *c: (_ for _ in ()).throw(RuntimeError("no keyboard")),
                   get=lambda: clip["v"], put=lambda t: clip.update(v=t) or True, pause=0)
    assert clip["v"] == "old"


def test_compose_and_literal_paths_through_run():
    wrote = []

    class D(Desktop):
        def write_in(self, app, title, program, text, label):
            wrote.append(text)
            return "Done", {"ok": True}

    d = D(ui=FakeUi([]), keys=lambda *c: None, launcher=lambda p: None)
    desktop_run("type buy milk in notepad", d, compose=lambda r: "SHOULD NOT BE USED")
    desktop_run("write a letter about leave in notepad", d, compose=lambda r: f"Dear manager ({r})")
    assert wrote == ["buy milk", "Dear manager (a letter about leave)"]
    text, _ = desktop_run("write a letter about leave in notepad", d, compose=lambda r: None)
    assert "couldn't write that" in text and len(wrote) == 2


def test_open_any_installed_app_from_the_start_menu():
    ran = []
    runner = lambda cmd, **k: type("R", (), {"stdout": "VLC media player|VideoLAN.VLC\nVLC Docs Helper|X.Docs\n"})()  # noqa: E731
    assert find_start_app("vlc", runner) == ("VLC media player", "VideoLAN.VLC")
    text, data = open_installed("please open vlc", runner, ran.append)
    assert ran == ["shell:AppsFolder\\VideoLAN.VLC"] and text == "Opening VLC media player."
    none = lambda cmd, **k: type("R", (), {"stdout": ""})()  # noqa: E731
    assert "couldn't find an app called zzz" in open_installed("open zzz", none, ran.append)[0]
    seen = []
    find_start_app("x'; rm -rf /", lambda cmd, **k: seen.append(cmd[-1]) or type("R", (), {"stdout": ""})())
    assert "'; rm" not in seen[0] and "rm -rf" in seen[0].replace("x rm", "x rm")  # quote and slash removed before PowerShell  # noqa: E501


def test_routes_for_writing_and_opening():
    from veda.agent.router import route
    assert route("write hello in notepad").name == "desktop"
    assert route("open notepad and write a letter to my boss").name == "desktop"
    assert route("open notepad").name == "open_app"
    assert route("open vlc").name == "open_any_app"
    assert route("remind me to open notepad tomorrow").name == "set_reminder"
    assert route("start studying").name == "study_start"
