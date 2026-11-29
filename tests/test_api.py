# covers: F5, P1, S1
"""Local web API and chat page (F5, S1), including local-only and CSRF guards."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_file
from veda.agent.assistant import Assistant
from veda.agent.registry import Registry
from veda.api import create_app

H = {"X-VEDA": "1"}


class NoLlm:
    def run(self, text):
        raise ConnectionError("down")


@pytest.fixture
def client(cfg, safety, tmp_path):
    temp = tmp_path / "Temp"
    make_file(temp / "a.tmp", 100, age_days=2)
    cfg["junk"]["temp_dirs"] = [temp]
    cfg["junk"]["downloads_dir"] = tmp_path / "none"
    cfg["scan"]["default_root"] = temp
    assistant = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=NoLlm())
    app = create_app(assistant, allowed_hosts=("testserver", "127.0.0.1"))
    return TestClient(app), temp


def test_page_health_and_tools(client):
    c, _ = client
    page = c.get("/")
    assert page.status_code == 200
    for element in ('id="log"', 'id="q"', "Approve", "Reject", 'id="undo"', "thinking...", "Can't reach VEDA"):
        assert element in page.text
    assert c.get("/health").json()["status"] == "ok"
    assert any(t["name"] == "clean_junk" for t in c.get("/tools").json())


def test_chat_approve_undo_flow(client):
    c, temp = client
    r = c.post("/chat", json={"message": "clean junk"}, headers=H).json()
    sid, pid = r["session_id"], r["proposal"]["id"]
    assert r["proposal"]["count"] == 1
    assert c.get(f"/proposals/{pid}").json()["status"] == "proposed"
    ok = c.post(f"/proposals/{pid}/approve", json={"session_id": sid}, headers=H).json()
    assert "Moved 1 files" in ok["text"] and not (temp / "a.tmp").exists()
    assert c.post("/undo", headers=H).json()["ok"] is True
    assert (temp / "a.tmp").exists()


def test_reject_and_missing_proposal(client):
    c, temp = client
    pid = c.post("/chat", json={"message": "clean junk"}, headers=H).json()["proposal"]["id"]
    assert c.post(f"/proposals/{pid}/reject", headers=H).json()["ok"] is True
    assert (temp / "a.tmp").exists()
    assert c.get("/proposals/999").status_code == 404
    assert c.post("/proposals/999/approve", json={}, headers=H).status_code == 404


def test_session_keeps_pending_for_yes(client):
    c, temp = client
    sid = c.post("/chat", json={"message": "clean junk"}, headers=H).json()["session_id"]
    r = c.post("/chat", json={"message": "yes, do it", "session_id": sid}, headers=H).json()
    assert "Moved 1 files" in r["text"] and not (temp / "a.tmp").exists()


def test_post_without_csrf_header_is_refused(client):
    c, temp = client
    assert c.post("/undo").status_code == 403
    assert c.post("/chat", json={"message": "clean junk"}).status_code == 403


def test_foreign_host_is_refused(client):
    c, _ = client
    assert c.get("/health", headers={"Host": "evil.example.com"}).status_code == 403


def test_input_validation(client):
    c, _ = client
    assert c.post("/chat", json={"message": ""}, headers=H).status_code == 422
    assert c.post("/chat", json={"message": "x" * 5000}, headers=H).status_code == 422
