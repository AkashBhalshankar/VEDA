"""Local FastAPI backend: chat, proposals (approve / reject), undo and a minimal web chat page.

Bind to 127.0.0.1 only: VEDA controls this PC, so it must never listen on the network.
"""

from __future__ import annotations

import secrets
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from veda import __version__
from veda.agent.assistant import Assistant, Reply, Session

STATIC = Path(__file__).parent / "static"
MAX_SESSIONS = 50


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


class ApproveIn(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    second_confirm: bool = False


class ReplyOut(BaseModel):
    session_id: str
    text: str
    intent: str | None = None
    proposal: dict | None = None
    needs_second_confirm: bool = False
    data: object = None


LOCAL_HOSTS = ("127.0.0.1", "localhost")
CSRF_HEADER = "x-veda"


def create_app(assistant: Assistant, allowed_hosts: tuple[str, ...] = LOCAL_HOSTS) -> FastAPI:
    """Build the app around an Assistant (tests pass one with fakes)."""
    app = FastAPI(title="VEDA", version=__version__)
    sessions: dict[str, Session] = {}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # DNS rebinding guard: the Host header must name this machine.
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in allowed_hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        # CSRF guard: other websites cannot add a custom header without a CORS preflight (which we never allow).
        if request.method != "GET" and request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": f"missing {CSRF_HEADER} header"}, status_code=403)
        return await call_next(request)
    lock = threading.Lock()  # tools touch the db and disk; one request at a time keeps it simple and safe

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

    return app
