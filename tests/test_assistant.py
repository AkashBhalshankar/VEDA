# covers: P1, F1, F2, F3, F4
"""Journey for P1 through the assistant: the Phase 1 acceptance flow plus LLM fallback, with fakes only."""

import os

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from tests.conftest import FakeProcesses, make_file
from veda.agent.assistant import Assistant, Session
from veda.agent.graph import LlmAgent
from veda.agent.registry import Registry


class FailingLlm:
    def run(self, text):
        raise ConnectionError("ollama down")


class ToolCallingFake(GenericFakeChatModel):
    """Fake chat model that supports bind_tools (returns scripted messages)."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def world(cfg, safety, tmp_path):
    """A fake PC: home folder with big files, temp junk, downloads."""
    home = tmp_path / "pc"
    make_file(home / "Videos" / "trip.mp4", 8000)
    make_file(home / "Documents" / "cv.pdf", 300)
    temp = tmp_path / "Temp"
    make_file(temp / "a.tmp", 100, age_days=2)
    make_file(temp / "b.tmp", 200, age_days=2)
    cfg["scan"]["default_root"] = home
    cfg["junk"]["temp_dirs"] = [temp]
    cfg["junk"]["downloads_dir"] = tmp_path / "no-downloads"
    registry = Registry(cfg, safety, junk_env={})
    return {"home": home, "temp": temp, "registry": registry,
            "assistant": Assistant(cfg, safety, registry, llm=FailingLlm())}


def test_acceptance_disk_clean_approve_undo(world, fake_bin):
    a, s = world["assistant"], Session()
    disk = a.handle("what's eating my disk?", s)
    assert disk.intent == "disk_usage"
    lines = disk.text.splitlines()
    assert "Videos" in lines[1] and "Documents" in lines[2]  # ranked biggest first
    assert any("trip.mp4" in line for line in lines)

    dry = a.handle("clean junk", s)
    assert dry.proposal["status"] == "proposed" and dry.proposal["count"] == 2
    assert "Dry run: 2 files" in dry.text and (world["temp"] / "a.tmp").exists()

    done = a.handle("yes, do it", s)
    assert "Moved 2 files" in done.text and s.pending is None
    assert not (world["temp"] / "a.tmp").exists() and len(list(fake_bin.bin_root.glob("$R*"))) == 2

    undo = a.handle("undo that", s)
    assert "Restored 2 files" in undo.text
    assert (world["temp"] / "a.tmp").exists() and (world["temp"] / "b.tmp").exists()


def test_cancel_and_confirm_without_pending(world):
    a, s = world["assistant"], Session()
    assert a.handle("yes", s).text == "Nothing is waiting for approval."
    a.handle("clean junk", s)
    assert "Cancelled" in a.handle("no", s).text and (world["temp"] / "a.tmp").exists()
    assert a.handle("cancel", s).text == "Okay."


def test_second_confirmation_conversation(world, cfg):
    cfg["safety"]["second_confirm_files"] = 1
    a, s = world["assistant"], Session()
    a.handle("clean junk", s)
    first = a.handle("yes do it", s)
    assert first.needs_second_confirm and "confirm again" in first.text and s.pending is not None
    assert "Moved 2 files" in a.handle("confirm again", s).text


def test_new_proposal_replaces_old_one(world, safety):
    a, s = world["assistant"], Session()
    first = a.handle("clean junk", s).proposal
    second = a.handle("clean junk", s).proposal
    assert safety.get(first["id"]).status == "rejected" and s.pending == second["id"]


def test_kill_flow_through_chat(cfg, safety, world, monkeypatch):
    from veda.tools import system

    monkeypatch.setattr(system, "find_processes", lambda q: [{"pid": 1234, "name": "notepad.exe", "memory": 1}])
    a, s = world["assistant"], Session()
    prop = a.handle("kill notepad", s)
    assert prop.proposal and "notepad.exe" in prop.text
    assert "Ended notepad.exe" in a.handle("yes", s).text
    monkeypatch.setattr(system, "find_processes", lambda q: [{"pid": 1, "name": "a"}, {"pid": 2, "name": "a"}])
    assert "2 matches" in a.handle("kill a", s).text


def test_read_only_tools_answer_briefly(world, monkeypatch):
    from veda.tools import health

    monkeypatch.setattr(health, "snapshot", lambda: {
        "cpu_percent": 10, "ram": {"percent": 50}, "disks": [{"mount": "C:\\", "percent": 97}],
        "battery": {"percent": 80, "plugged": True}, "uptime_sec": 3700})
    monkeypatch.setattr(health, "temperatures", lambda: {"available": False, "sensors": [], "note": "unavailable"})
    monkeypatch.setattr(health, "smart_status", lambda: {"available": True, "disks": [{"name": "SSD", "health": "OK"}]})
    monkeypatch.setattr(health, "startup_apps", lambda: [{"name": "Spotify", "source": "HKCU Run"}])
    a, s = world["assistant"], Session()
    assert a.handle("system health", s).text.startswith("CPU 10%, RAM 50%, disks C:\\ 97%, battery 80% (charging)")
    assert "unavailable" in a.handle("temperatures", s).text
    assert "SSD OK" in a.handle("disk health", s).text
    assert "Spotify" in a.handle("startup apps", s).text
    assert "Junk: 2 files" in a.handle("show junk", s).text
    assert "No duplicates" in a.handle("find duplicates", s).text
    assert "No files over" in a.handle("old files", s).text
    assert "trip.mp4" in a.handle("biggest files", s).text
    assert "Try:" in a.handle("help", s).text
    assert "Not found" in a.handle(r"what's eating my disk Z:\nowhere\here", s).text


def test_registry_reports_tool_errors_and_unknown_tools(world):
    reg = world["registry"]
    assert reg.call("nope").text == "Unknown tool 'nope'."
    assert "failed" in reg.call("kill_process", {}).text  # missing required arg
    names = {t["name"] for t in reg.describe()}
    assert {"disk_usage", "clean_junk", "kill_process"} <= names


def test_llm_down_gives_brief_help(world):
    reply = world["assistant"].handle("write a haiku about my laptop", Session())
    assert reply.intent == "llm_error" and "Ollama" in reply.text


def test_llm_agent_calls_tools_via_langgraph(cfg, world):
    model = ToolCallingFake(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "find_junk", "args": {}, "id": "call1"}]),
        AIMessage(content="You have 2 junk files."),
    ]))
    agent = LlmAgent(cfg, world["registry"], model=model)
    assert agent.run("is there anything I can tidy up?") == "You have 2 junk files."


def test_llm_proposal_shows_exact_dry_run(cfg, world, safety):
    model = ToolCallingFake(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "clean_junk", "args": {}, "id": "c1"}]),
        AIMessage(content="I deleted everything!"),  # the model's claim must not reach the user
    ]))
    a = Assistant(cfg, safety, world["registry"], llm=LlmAgent(cfg, world["registry"], model=model))
    s = Session()
    reply = a.handle("tidy my computer please", s)
    assert reply.intent == "llm" and reply.text.startswith("Dry run: 2 files") and s.pending
    assert (world["temp"] / "a.tmp").exists()  # nothing applied by the LLM


def test_cli_chat_once_and_repl(world, cfg, capsys):
    from veda.main import run_chat

    a = world["assistant"]
    assert run_chat(cfg, "clean junk", assistant=a) == 0
    assert run_chat(cfg, "yes, do it", assistant=a) == 0  # pending proposal picked up from the db
    out = capsys.readouterr().out
    assert "Dry run" in out and "Moved 2 files" in out
    inputs = iter(["undo that", "", "exit"])
    assert run_chat(cfg, None, assistant=a, read=lambda _p: next(inputs)) == 0
    assert "Restored 2 files" in capsys.readouterr().out
    assert os.path.exists(world["temp"] / "a.tmp")

    def eof(_p):
        raise EOFError

    assert run_chat(cfg, None, assistant=a, read=eof) == 0


def test_kill_uses_fake_processes_only(safety):
    assert isinstance(safety.processes, FakeProcesses)
