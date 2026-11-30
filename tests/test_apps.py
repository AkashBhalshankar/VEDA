"""Opening programs by voice, and speaking file results like a person."""

from veda.agent.registry import say_biggest, say_place
from veda.agent.router import route
from veda.tools.apps import open_app


def test_open_camera_is_routed_not_chatted():
    r = route("open camera to record my video")
    assert r and r.name == "desktop"  # opens the Camera and starts recording
    assert route("open camera").name == "open_app"
    assert route("turn on the webcam").name == "open_app"
    assert route("open settings").name == "open_app"


def test_other_sentences_unchanged():
    assert route("start focus timer").name == "focus_timer"
    assert route("what is eating my disk").name == "disk_usage"
    assert route("how do i open a bank account") is None


def test_open_app_launches_only_listed_programs():
    seen = []
    text, data = open_app("open camera to record my video", launcher=seen.append)
    assert seen == ["microsoft.windows.camera:"] and data["ok"] and "Camera" in text
    text, data = open_app("open something weird", launcher=seen.append)
    assert data is None and len(seen) == 1


def test_open_app_reports_failure():
    def boom(_):
        raise OSError("not installed")
    text, data = open_app("open notepad", launcher=boom)
    assert "couldn't open" in text and data["ok"] is False


def test_speaks_places_naturally():
    p = r"C:\Users\akash\Downloads\Unconfirmed 846947.crdownload"
    assert say_place(p) == "your Downloads folder on the C drive"
    said = say_biggest([{"path": p, "size": 407.6e6}, {"path": r"D:\x\a.mp4", "size": 369.7e6}], "C:\\")
    assert "unfinished download" in said and "Downloads folder on the C drive" in said and "\\" not in said
