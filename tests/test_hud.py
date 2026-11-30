# covers: F1, F2, P1, S1, S2, S3
"""HUD backend (Phase 3): score, alerts, briefing, status, history, WebSocket, alert actions, voice state."""

from contextlib import closing
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_file
from veda import db
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.api import create_app
from veda.api.hub import Hub, VoiceService
from veda.doctor import CheckResult
from veda.hud import HudService, greeting
from veda.tools.alerts import alert_commands, health_score, make_alerts

H = {"X-VEDA": "1"}
GB = 1024**3
LIMITS = {"disk_percent": 85, "ram_percent": 85, "cpu_percent": 90, "temp_c": 85, "battery_percent": 15}


def snap(cpu=10, ram=50, disk=50, battery=None, mount="C:\\"):
    return {"cpu_percent": cpu, "ram": {"percent": ram, "total": 16 * GB, "used": 8 * GB},
            "disks": [{"mount": mount, "percent": disk, "free": 4.9 * GB, "total": 200 * GB, "used": 195 * GB}],
            "battery": battery, "uptime_sec": 3 * 86400 + 7200}


HOT = {"available": True, "sensors": [{"name": "zone", "celsius": 92.0}]}


# ---- score and alerts ----------------------------------------------------------------------------

def test_healthy_pc_scores_100_without_alerts():
    assert health_score(snap()) == (100, [])
    assert make_alerts(snap(), LIMITS) == []


def test_score_drops_with_reasons():
    score, reasons = health_score(snap(cpu=95, ram=92, disk=98, battery={"percent": 9, "plugged": False}), HOT)
    assert score == 100 - 15 - 20 - 25 - 20 - 10
    assert any("almost full" in r for r in reasons) and any("hot" in r for r in reasons)
    assert health_score(snap(cpu=80, ram=85, disk=90), {"available": True, "sensors": [{"celsius": 82}]})[0] == \
        100 - 5 - 8 - 10 - 8
    assert health_score(snap(cpu=100, ram=100, disk=100, battery={"percent": 1, "plugged": False}), HOT)[0] >= 0


def test_alerts_have_actions():
    found = make_alerts(snap(cpu=95, ram=90, disk=98, battery={"percent": 9, "plugged": False}), LIMITS, HOT)
    ids = [a["id"] for a in found]
    assert ids == ["disk-c", "ram", "cpu", "temp", "battery"]
    disk = found[0]
    assert disk["level"] == "high" and disk["title"] == "C: is 98% full" and "4.9 GB free" in disk["detail"]
    assert [a["label"] for a in disk["actions"]] == ["Clean junk", "Review first"]
    assert alert_commands(found) >= {"clean junk", "what's eating my disk C:", "top processes"}
    assert make_alerts(snap(battery={"percent": 9, "plugged": True}), LIMITS) == []  # charging: fine


def test_greeting_by_time_of_day():
    assert greeting("Akash", datetime(2026, 1, 1, 8)) == "Good morning, Akash."
    assert greeting("Akash", datetime(2026, 1, 1, 14)) == "Good afternoon, Akash."
    assert greeting("", datetime(2026, 1, 1, 21)) == "Good evening."
    assert greeting("Akash", datetime(2026, 1, 1, 0, 6)) == "Good evening, Akash."  # just after midnight


# ---- HudService ----------------------------------------------------------------------------------

@pytest.fixture
def hud(cfg):
    calls = {"temps": 0}
    now = [1000.0]

    def temps():
        calls["temps"] += 1
        return {"available": False, "sensors": []}

    service = HudService(cfg, snapshot=lambda: snap(disk=98), temps=temps, clock=lambda: now[0])
    service.calls, service.now = calls, now
    return service


def test_metrics_message_and_cached_temperatures(hud, cfg):
    m = hud.metrics()
    assert m["type"] == "metrics" and m["cpu"] == 10 and m["ram"] == 50 and m["disk"] == 98
    assert m["score"] == 75 and m["alerts"][0]["id"] == "disk-c"
    hud.metrics()
    assert hud.calls["temps"] == 1  # cached
    hud.now[0] += cfg["hud"]["temp_interval_sec"]
    hud.metrics()
    assert hud.calls["temps"] == 2


def test_health_history_is_recorded_once_per_interval(hud, cfg):
    hud.metrics()
    hud.metrics()
    hud.now[0] += cfg["hud"]["history_sec"]
    hud.metrics()
    with closing(db.connect(cfg["paths"]["db_file"])) as conn:
        rows = conn.execute("SELECT cpu, ram, disk, score FROM health_history").fetchall()
    assert [tuple(r) for r in rows] == [(10.0, 50.0, 98.0, 75)] * 2


def test_temperature_errors_do_not_break_metrics(cfg):
    def boom():
        raise RuntimeError("no sensor")

    assert HudService(cfg, snapshot=snap, temps=boom).metrics()["temps"]["available"] is False


def test_briefing(hud, cfg, tmp_path):
    downloads = tmp_path / "dl"
    make_file(downloads / "new.pdf")
    make_file(downloads / "old.zip", age_days=5)
    cfg["junk"]["downloads_dir"] = downloads
    cfg["user_name"] = "Akash"
    hud.now[0] = __import__("time").time()
    b = hud.briefing(now=datetime(2026, 1, 1, 9))
    assert b["greeting"] == "Good morning, Akash." and b["score"] == 75 and b["alerts"] == 1
    assert b["new_downloads"] == 1
    assert b["lines"][0].startswith("Health score 75/100 (C:")
    assert b["lines"][2] == "1 new file in Downloads today" and b["lines"][3] == "Up 3 days 2 h"


def test_status_checks_and_greeting(hud, cfg):
    cfg["user_name"] = "Akash"
    ok_mic = lambda: CheckResult("microphone", "ok", "Laptop Mic")  # noqa: E731
    st = hud.status(ollama_ok=lambda: True, mic=ok_mic, internet=lambda: False)
    names = [c["name"] for c in st["checks"]]
    assert names == ["Backend", "Ollama", "Microphone", "Disk", "Internet", "Voice"]
    assert st["ok"] and st["greeting"].endswith(", Akash, all systems online.")
    assert st["checks"][3]["status"] == "warn" and st["checks"][4]["status"] == "warn"
    down = hud.status(ollama_ok=lambda: False, mic=ok_mic, internet=lambda: True)
    assert not down["ok"] and down["greeting"].endswith("1 system offline.")


def test_internet_check_handles_bad_config(hud, cfg):
    cfg["hud"]["internet_check"] = "not-a-host"
    assert hud.internet() is False


# ---- API -----------------------------------------------------------------------------------------

class NoLlm:
    def run(self, text):
        raise ConnectionError("down")


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def speak(self, text, lang):
        self.said.append((text, lang))


@pytest.fixture
def app_parts(cfg, safety, tmp_path, hud):
    temp = tmp_path / "Temp"
    make_file(temp / "a.tmp", 100, age_days=2)
    cfg["junk"]["temp_dirs"] = [temp]
    cfg["junk"]["downloads_dir"] = tmp_path / "none"
    cfg["scan"]["default_root"] = temp
    cfg["hud"]["interval_sec"] = 0.05
    assistant = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    hub, speaker = Hub(), FakeSpeaker()
    app = create_app(assistant, allowed_hosts=("testserver", "127.0.0.1"), hud=hud, hub=hub, speaker=speaker)
    return {"client": TestClient(app), "hub": hub, "speaker": speaker, "temp": temp, "assistant": assistant}


def test_websocket_streams_metrics_and_events(app_parts):
    c, hub = app_parts["client"], app_parts["hub"]
    with c.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"type": "voice_state", "state": "off"}
        assert ws.receive_json() == {"type": "mute", "muted": False}
        first = ws.receive_json()
        assert first["type"] == "metrics" and first["disk"] == 98 and first["alerts"]
        hub.set_voice_state("listening")
        seen = [ws.receive_json() for _ in range(6)]
        assert {"type": "voice_state", "state": "listening"} in seen
        assert sum(1 for m in seen if m["type"] == "metrics") >= 1  # keeps updating live


def test_websocket_rejects_foreign_origin(app_parts):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with app_parts["client"].websocket_connect("/ws", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_alert_button_creates_a_proposal_then_approve(app_parts):
    c, temp = app_parts["client"], app_parts["temp"]
    r = c.post("/alerts/action", json={"command": "clean junk"}, headers=H).json()
    assert r["proposal"]["status"] == "proposed" and r["proposal"]["count"] == 1 and (temp / "a.tmp").exists()
    ok = c.post(f"/proposals/{r['proposal']['id']}/approve", json={"session_id": r["session_id"]}, headers=H).json()
    assert "Moved 1 files" in ok["text"] and not (temp / "a.tmp").exists()


def test_alert_endpoint_only_accepts_alert_commands(app_parts):
    c = app_parts["client"]
    assert c.post("/alerts/action", json={"command": "kill explorer"}, headers=H).status_code == 400
    assert c.post("/alerts/action", json={"command": "what's eating my disk D:"}, headers=H).status_code == 200
    assert c.post("/alerts/action", json={"command": "clean junk"}).status_code == 403  # CSRF header still needed


def test_metrics_briefing_status_voice_endpoints(app_parts, monkeypatch):
    c = app_parts["client"]
    assert c.get("/metrics").json()["score"] == 75
    assert "greeting" in c.get("/briefing").json()
    monkeypatch.setattr("veda.hud.HudService.internet", lambda self: True)
    monkeypatch.setattr("veda.doctor.check_ollama", lambda cfg: (CheckResult("ollama", "ok", "up"), []))
    monkeypatch.setattr("veda.doctor.check_mic", lambda: CheckResult("microphone", "ok", "mic"))
    st = c.get("/status").json()
    assert st["ok"] and len(st["checks"]) == 6
    assert c.get("/voice/state").json() == {"state": "off", "muted": False}


def test_mute_endpoint_sets_toggles_and_needs_the_csrf_header(app_parts):
    c = app_parts["client"]
    assert c.post("/voice/mute", json={"muted": True}).status_code == 403
    assert c.post("/voice/mute", json={"muted": True}, headers=H).json() == {"muted": True}
    assert c.get("/voice/state").json()["muted"] is True
    assert c.post("/voice/mute", json={}, headers=H).json() == {"muted": False}  # no value = toggle
    assert c.post("/voice/mute", json={"muted": "maybe"}, headers=H).status_code == 422
    with c.websocket_connect("/ws") as ws:
        kinds = {ws.receive_json()["type"] for _ in range(3)}
    assert {"voice_state", "mute"} <= kinds


def test_speak_endpoint(app_parts, cfg):
    c, speaker = app_parts["client"], app_parts["speaker"]
    assert c.post("/speak", json={"text": "Good evening, all systems online."}, headers=H).json() == {"spoken": True}
    assert speaker.said == [("Good evening, all systems online.", "en")]
    assert c.post("/speak", json={"text": "x", "language": "fr"}, headers=H).status_code == 422
    cfg["voice"]["speak"] = False
    assert c.post("/speak", json={"text": "hi"}, headers=H).json()["spoken"] is False


def test_hud_page_served_when_built(cfg, safety, tmp_path, hud):
    assistant = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    c = TestClient(create_app(assistant, allowed_hosts=("testserver",), hud=hud))
    assert "not built" in c.get("/hud/").text
    dist = tmp_path / "dist"
    make_file(dist / "index.html").write_text("<div id='root'>VEDA HUD</div>")
    cfg["hud"]["dist_dir"] = dist
    c2 = TestClient(create_app(assistant, allowed_hosts=("testserver",), hud=hud))
    assert "VEDA HUD" in c2.get("/hud/").text


# ---- voice service -------------------------------------------------------------------------------

def test_voice_service_publishes_state_and_turns(cfg, app_parts):
    from veda.voice.pipeline import VoicePipeline
    from veda.voice.stt import Transcript

    class Stt:
        def transcribe(self, audio):
            return Transcript("help", "en", 0.9, -0.2, 0.0, "fake", True, 0.1)

        def release_idle(self, idle):
            pass

    class Quiet:
        def speak(self, text, lang):
            pass

        def release_idle(self, idle):
            pass

    class Player:
        def stop(self):
            pass

        def busy(self):
            return False

    class Rec:
        def record(self, keep_going, max_sec):
            while keep_going():
                pass
            return np.zeros(16000, np.float32)

    cfg["voice"]["wake"]["enabled"] = False  # this test covers push-to-talk; wake mode has its own tests
    keys = iter([True, True, False])
    hub = Hub()
    pipeline = VoicePipeline(cfg, app_parts["assistant"], stt=Stt(), translator=None, speaker=Quiet(),
                             player=Player(), vad=lambda a: a, denoiser=lambda a: a)
    service = VoiceService(hub, pipeline, Session(), "ctrl+space", recorder=Rec(),
                           is_pressed=lambda hk: next(keys, False))
    service.start()
    for _ in range(200):
        _, events = hub.since(0)
        if any(e["type"] == "voice_turn" for e in events):
            break
        __import__("time").sleep(0.01)
    service.stop()
    service.thread.join(5)
    _, events = hub.since(0)
    states = [e["state"] for e in events if e["type"] == "voice_state"]
    assert states[:3] == ["idle", "listening", "thinking"] and states[-1] == "off"
    turn = next(e for e in events if e["type"] == "voice_turn")
    assert turn["heard"] == "help" and "Try:" in turn["reply"]


def test_build_server_with_voice(cfg, app_parts):
    from veda.main import build_server

    app, service = build_server(cfg, voice=False, assistant=app_parts["assistant"])
    assert service is None and app.state.hub.voice_state == "off"
    app2, service2 = build_server(cfg, voice=True, assistant=app_parts["assistant"],
                                  voice_deps={"recorder": object(), "is_pressed": lambda hk: False})
    assert isinstance(service2, VoiceService) and service2.hotkey == "ctrl+space"
