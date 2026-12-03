"""Local FastAPI backend: chat, proposals, undo, HUD data (WebSocket metrics, alerts, briefing, status), speech.

Bind to 127.0.0.1 only: VEDA controls this PC, so it must never listen on the network.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from veda import __version__
from veda.agent.assistant import Assistant, Reply, Session
from veda.api.hub import Hub
from veda.api.panels import SCREENS, Panels
from veda.hud import HudService

STATIC = Path(__file__).parent / "static"
MAX_SESSIONS = 50
LOCAL_HOSTS = ("127.0.0.1", "localhost")
CSRF_HEADER = "x-veda"
EXTRA_ORIGINS = ("tauri://localhost", "http://tauri.localhost", "https://tauri.localhost")
# Alert buttons may only send these commands (cleanup still produces a dry run that needs approval).
ALERT_COMMANDS = re.compile(r"^(clean junk|top processes|top processes by cpu|what's eating my disk [A-Za-z]:)$")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


class StudyDayIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    done: bool = True


class StudyTaskIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    index: int = Field(ge=0, le=5000)
    done: bool = True


class TopicIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    minutes: int = Field(default=30, ge=5, le=480)


class TopicRemoveIn(BaseModel):
    id: int = Field(ge=1)


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ApproveIn(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    second_confirm: bool = False


class AlertIn(BaseModel):
    command: str = Field(min_length=1, max_length=100)
    session_id: str | None = Field(default=None, max_length=64)


class MuteIn(BaseModel):
    muted: bool | None = None


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    language: str = Field(default="en", pattern="^(en|te|hi)$")


class ReplyOut(BaseModel):
    session_id: str
    text: str
    intent: str | None = None
    proposal: dict | None = None
    needs_second_confirm: bool = False
    data: object = None


def _host_ok(host_header: str | None, allowed: tuple[str, ...]) -> bool:
    host = (host_header or "").rsplit(":", 1)[0].strip("[]")
    return host in allowed


def create_app(assistant: Assistant, allowed_hosts: tuple[str, ...] = LOCAL_HOSTS, hud: HudService | None = None,
               hub: Hub | None = None, speaker=None) -> FastAPI:
    """Build the app around an Assistant (tests pass one with fakes)."""
    cfg = assistant.cfg
    app = FastAPI(title="VEDA", version=__version__)
    hub = hub or Hub()
    hud = hud or HudService(cfg)
    app.state.hub, app.state.hud = hub, hud
    panels = Panels(assistant, hud, hub)
    assistant.on_ui = hub.publish  # the HUD switches to the screen an answer is about
    assistant.registry.ui_event = hub.publish  # "show me the system screen"
    sessions: dict[str, Session] = {}
    lock = hub.lock
    speaker_box = {"speaker": speaker}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # DNS rebinding guard: the Host header must name this machine.
        if not _host_ok(request.headers.get("host"), allowed_hosts):
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        # CSRF guard: other websites cannot add a custom header without a CORS preflight (which we never allow).
        if request.method != "GET" and request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": f"missing {CSRF_HEADER} header"}, status_code=403)
        return await call_next(request)

    def session_for(sid: str | None) -> tuple[str, Session]:
        if sid and sid in sessions:
            return sid, sessions[sid]
        if len(sessions) >= MAX_SESSIONS:
            sessions.pop(next(iter(sessions)))
        sid = secrets.token_hex(8)
        sessions[sid] = Session()
        return sid, sessions[sid]

    def out(sid: str, reply: Reply) -> ReplyOut:
        return ReplyOut(session_id=sid, text=reply.text, intent=reply.intent, proposal=reply.proposal,
                        needs_second_confirm=reply.needs_second_confirm, data=reply.data)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/tools")
    def tools() -> list[dict]:
        return assistant.registry.describe()

    @app.post("/chat", response_model=ReplyOut)
    def chat(body: ChatIn) -> ReplyOut:
        with lock:
            sid, session = session_for(body.session_id)
            return out(sid, assistant.handle(body.message, session))

    @app.get("/proposals/{action_id}")
    def get_proposal(action_id: int) -> dict:
        prop = assistant.safety.get(action_id)
        if prop is None:
            raise HTTPException(404, "no such proposal")
        return prop.to_dict()

    @app.post("/proposals/{action_id}/approve", response_model=ReplyOut)
    def approve(action_id: int, body: ApproveIn) -> ReplyOut:
        with lock:
            if assistant.safety.get(action_id) is None:
                raise HTTPException(404, "no such proposal")
            sid, session = session_for(body.session_id)
            return out(sid, assistant.approve(action_id, session, second=body.second_confirm))

    @app.post("/proposals/{action_id}/reject")
    def reject(action_id: int) -> dict:
        with lock:
            return assistant.safety.reject(action_id).to_dict()

    @app.post("/undo")
    def undo() -> dict:
        with lock:
            return assistant.safety.undo().to_dict()

    # ---- HUD -------------------------------------------------------------------------------------

    @app.post("/alerts/action", response_model=ReplyOut)
    def alert_action(body: AlertIn) -> ReplyOut:
        if not ALERT_COMMANDS.match(body.command):
            raise HTTPException(400, "not an alert action")
        with lock:
            sid, session = session_for(body.session_id)
            return out(sid, assistant.handle(body.command, session))

    @app.get("/metrics")
    def metrics() -> dict:
        return hud.metrics()

    @app.get("/briefing")
    def briefing() -> dict:
        return hud.briefing()

    @app.get("/status")
    def status() -> dict:
        return hud.status()

    @app.get("/pending")
    def pending() -> list[dict]:
        return panels._pending()

    @app.post("/study/task")
    def study_task(body: StudyTaskIn) -> dict:
        if not assistant.registry.study.tick(body.date, body.index, body.done):
            raise HTTPException(404, "no such study task")
        return {"ok": True, "done": body.done}

    @app.post("/study/day")
    def study_day(body: StudyDayIn) -> dict:
        if assistant.registry.study_plan.set_day_done(body.date, body.done) is None:
            raise HTTPException(404, "no such study day")
        hub.publish({"type": "navigate", "screen": "study"})
        return {"ok": True}

    @app.post("/study/topic")
    def study_topic(body: TopicIn) -> dict:
        topic = assistant.registry.study_plan.topics.add(body.name, body.minutes)
        return {"ok": True, "topic": topic}

    @app.post("/study/topic/remove")
    def study_topic_remove(body: TopicRemoveIn) -> dict:
        if assistant.registry.study_plan.topics.remove(body.id) is None:
            raise HTTPException(404, "no such topic")
        return {"ok": True}

    @app.post("/study/plan")
    def study_plan(body: PlanIn) -> dict:
        hit = assistant.registry.study_plan.switch(body.name)
        if hit is None:
            raise HTTPException(404, "no such plan")
        return {"ok": True, "plan": hit["title"]}

    @app.post("/study/start")
    def study_start() -> dict:
        with lock:
            text, _data = assistant.registry.study.start()
        hub.publish({"type": "navigate", "screen": "study"})
        return {"ok": True, "text": text}

    @app.get("/panel/{name}")
    def panel(name: str, date: str | None = None) -> dict:
        if name not in SCREENS:
            raise HTTPException(404, "no such screen")
        if date is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise HTTPException(422, "date must be YYYY-MM-DD")
        return panels.get(name, date)

    @app.get("/voice/state")
    def voice_state() -> dict:
        return {"state": hub.voice_state, "muted": hub.muted}

    @app.post("/voice/mute")
    def voice_mute(body: MuteIn) -> dict:
        """Mute or unmute the microphone; `muted` omitted = toggle."""
        logging.getLogger("veda.hub").info("mute requested over the API (button, tray or phone): %s", body.muted)
        return {"muted": hub.toggle_mute() if body.muted is None else hub.set_muted(body.muted)}

    @app.post("/speak")
    def speak(body: SpeakIn) -> dict:
        if not cfg["voice"].get("speak", True):
            return {"spoken": False, "reason": "speech is off"}
        if speaker_box["speaker"] is None:
            from veda.voice.audio import Player
            from veda.voice.tts import Speaker

            speaker_box["speaker"] = Speaker(cfg, Player())
        try:
            speaker_box["speaker"].speak(body.text, body.language)
        except Exception as exc:  # missing voice model / no audio device
            return {"spoken": False, "reason": str(exc)[:200]}
        return {"spoken": True}

    def origin_ok(origin: str | None) -> bool:
        if not origin:
            return True  # non-browser local client (no CSRF risk)
        port = cfg["api"]["port"]
        allowed = {f"http://{h}:{port}" for h in allowed_hosts} | set(EXTRA_ORIGINS)
        return origin in allowed

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        if not _host_ok(websocket.headers.get("host"), allowed_hosts) or not origin_ok(
                websocket.headers.get("origin")):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        interval = float(cfg["hud"]["interval_sec"])
        last_seq, next_metrics = hub.seq, 0.0
        await websocket.send_json({"type": "voice_state", "state": hub.voice_state})
        await websocket.send_json({"type": "mute", "muted": hub.muted})
        try:
            while True:
                now = time.monotonic()
                if now >= next_metrics:
                    await websocket.send_json(await run_in_threadpool(hud.metrics))
                    next_metrics = now + interval
                last_seq, events = hub.since(last_seq)
                for event in events:
                    await websocket.send_json(event)
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, RuntimeError):
            return

    dist = Path(cfg["hud"]["dist_dir"])
    if (dist / "index.html").exists():
        app.mount("/hud", StaticFiles(directory=dist, html=True), name="hud")
    else:
        @app.get("/hud/", response_class=HTMLResponse)
        def hud_missing() -> str:
            return "<p>HUD not built yet. Run <code>npm install</code> and <code>npm run build</code> in ui/.</p>"

    return app
